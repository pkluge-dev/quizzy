"""Generate quiz questions with Claude Haiku via the Claude CLI (your own logged-in account)
and add them to the database. Standard library only: run it on the server, not in the container.

Usage: python3 generate.py [--per-category 10] [--config quiz_config.md]
       python3 generate.py --rate    # give a difficulty to questions that don't have one yet
Needs the `claude` CLI installed and logged in (run `claude` once and /login).
"""
import argparse
import json
import random
import shutil
import subprocess
import urllib.error
import urllib.request
from contextlib import closing

from app.db import db

SCHEMA = {
    "type": "object",
    "properties": {"questions": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "question": {"type": "string"},
            "options": {"type": "array", "items": {"type": "string"}},
            "answer_index": {"type": "integer"},
            "explanation": {"type": "string"},
            "question_de": {"type": "string"},
            "options_de": {"type": "array", "items": {"type": "string"}},
            "explanation_de": {"type": "string"},
            "source": {"type": "string"},
            "source_url": {"type": "string"},
            "difficulty": {"type": "integer"},
        },
        "required": ["question", "options", "answer_index", "explanation",
                     "question_de", "options_de", "explanation_de", "source", "source_url", "difficulty"],
    }}},
    "required": ["questions"],
}

DIFFICULTY_SCALE = ("difficulty: 1 = easy (most adults know it), 2 = medium (general knowledge, needs some "
                    "thought), 3 = hard (enthusiast knowledge, but still fair to guess)")

RATE_SCHEMA = {
    "type": "object",
    "properties": {"ratings": {"type": "array", "items": {
        "type": "object",
        "properties": {"id": {"type": "integer"}, "difficulty": {"type": "integer"}},
        "required": ["id", "difficulty"],
    }}},
    "required": ["ratings"],
}


def parse_config(text):
    """Categories are '- ' bullets under a '# Categories' heading; everything else is directions."""
    directions, cats, in_cats = [], [], False
    for line in text.splitlines():
        if line.startswith("#"):
            in_cats = line.lstrip("#").strip().lower() == "categories"
            if in_cats:
                continue
        if in_cats:
            if line.strip().startswith("- "):
                cats.append(line.strip()[2:].strip())
        else:
            directions.append(line)
    return "\n".join(directions).strip(), cats


def valid(q):
    def text(key, limit=1000):
        return isinstance(q.get(key), str) and 0 < len(q[key].strip()) <= limit

    def options(key):
        o = q.get(key)
        return isinstance(o, list) and 2 <= len(o) <= 6 and len(set(o)) == len(o) and all(isinstance(x, str) for x in o)

    i = q.get("answer_index")
    return (text("question") and text("question_de")
            and text("explanation", 400) and text("explanation_de", 500)  # short; German runs a bit longer
            and text("source")  # every answer needs a source
            and options("options") and options("options_de") and len(q["options"]) == len(q["options_de"])
            and isinstance(i, int) and 0 <= i < len(q["options"])
            and q.get("difficulty") in (1, 2, 3))


def link_exists(url):
    """Catches made-up links: 404/410 or an unknown host means fake. Other errors (403 etc.) count as
    real, since many sites block scripts."""
    if not url.startswith("https://"):
        return False
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=10):
            return True
    except urllib.error.HTTPError as e:
        return e.code not in (404, 410)
    except (OSError, ValueError):
        return False


def ask_claude(claude, prompt, schema, key):
    """Returns the list under `key` in Haiku's structured output, or None if the CLI call failed."""
    proc = subprocess.run(
        [claude, "-p", "--model", "haiku", "--output-format", "json", "--json-schema", json.dumps(schema)],
        input=prompt, capture_output=True, text=True, encoding="utf-8",
    )
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        print(proc.stderr or proc.stdout)
        return None
    if out.get("is_error") or not isinstance(out.get("structured_output"), dict):
        print(out.get("result"))
        return None
    return out["structured_output"].get(key) or []


def rate_existing(claude, batch_size=40):
    """Has Haiku rate the difficulty of questions stored without one (difficulty 0)."""
    with closing(db()) as con:
        rows = con.execute("SELECT id, question, options, answer_index FROM questions WHERE difficulty = 0").fetchall()
    print(f"{len(rows)} questions to rate")
    for start in range(0, len(rows), batch_size):
        batch = rows[start:start + batch_size]
        prompt = (
            "Rate how hard each quiz question is for a general audience of friends and family, mixed ages. "
            f"Use this scale: {DIFFICULTY_SCALE}. Return exactly one rating per id.\n\n"
            + "\n".join(f"{r['id']}: {r['question']} (answer: {json.loads(r['options'])[r['answer_index']]})"
                        for r in batch)
        )
        ratings = ask_claude(claude, prompt, RATE_SCHEMA, "ratings")
        if ratings is None:
            print(f"batch {start // batch_size + 1}: failed")
            continue
        ids = {r["id"] for r in batch}
        good = [(x["difficulty"], x["id"]) for x in ratings
                if isinstance(x, dict) and x.get("id") in ids and x.get("difficulty") in (1, 2, 3)]
        with closing(db()) as con, con:
            con.executemany("UPDATE questions SET difficulty = ? WHERE id = ?", good)
        print(f"batch {start // batch_size + 1}: rated {len(good)} of {len(batch)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-category", type=int, default=10)
    ap.add_argument("--config", default="quiz_config.md")
    ap.add_argument("--rate", action="store_true", help="only rate the difficulty of unrated questions")
    args = ap.parse_args()

    claude = shutil.which("claude")
    if not claude:
        raise SystemExit("`claude` CLI not found: install Claude Code and log in first.")
    if args.rate:
        rate_existing(claude)
        return
    with open(args.config, encoding="utf-8") as f:
        directions, cats = parse_config(f.read())
    if not cats:
        raise SystemExit("No categories found: add '- Category' lines under a '# Categories' heading.")

    for cat in cats:
        with closing(db()) as con:
            existing = [r[0] for r in con.execute("SELECT question FROM questions WHERE category=?", (cat,))]
        prompt = (
            f'Write {args.per_category} multiple-choice quiz questions for the category "{cat}".\n\n'
            f"General directions:\n{directions}\n\n"
            "Each question has 4 answer options with exactly one correct; answer_index is the 0-based index "
            "of the correct option. The explanation is 1-2 short sentences on why that answer is right, ideally "
            "with an interesting fact. Facts must be accurate and unambiguous: leave out anything you are unsure of.\n"
            "Every question needs a credible source that confirms the answer: `source` names it (e.g. "
            "'Encyclopaedia Britannica: Cheetah', 'NASA: Mars Facts', an official or museum site, a major "
            "newspaper or reference work; not blogs or forums). `source_url` is the https link to that page, "
            "only if you are confident it exists, otherwise an empty string. Only write questions you can source.\n"
            "Write every question in English and in German: question/options/explanation are English, "
            "question_de/options_de/explanation_de are the same question in natural German (not a stiff "
            "translation), with options_de in exactly the same order as options. Avoid wordplay that only "
            "works in one language.\n"
            f"Rate each question's {DIFFICULTY_SCALE}."
        )
        if existing:
            prompt += "\n\nThese questions already exist, do not repeat them:\n" + "\n".join(f"- {q}" for q in existing)

        questions = ask_claude(claude, prompt, SCHEMA, "questions")
        if questions is None:
            print(f"{cat}: failed")
            continue

        rows = []  # built before opening the DB so slow link checks don't lock it for the app
        for q in questions:
            if not valid(q) or q["question"] in existing:
                continue
            # Shuffle (models like to put the right answer first), same order for both languages.
            order = list(range(len(q["options"])))
            random.shuffle(order)
            url = str(q.get("source_url") or "").strip()
            rows.append((cat, q["question"], json.dumps([q["options"][j] for j in order]),
                         order.index(q["answer_index"]), q["explanation"].strip(),
                         q["question_de"].strip(), json.dumps([q["options_de"][j] for j in order]),
                         q["explanation_de"].strip(), q["source"].strip(), url if link_exists(url) else "",
                         q["difficulty"]))
        with closing(db()) as con, con:
            con.executemany(
                "INSERT INTO questions(category, question, options, answer_index, explanation, question_de,"
                " options_de, explanation_de, source, source_url, difficulty) VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
        print(f"{cat}: added {len(rows)} ({sum(1 for r in rows if r[-2])} with a working link)")


if __name__ == "__main__":
    main()
