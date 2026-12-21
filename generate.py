"""Generate quiz questions with Claude Haiku via the Claude CLI (your own logged-in account)
and add them to the database. Standard library only: run it on the server, not in the container.

Usage: python3 generate.py [--per-category 10] [--config quiz_config.md]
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
            "source": {"type": "string"},
            "source_url": {"type": "string"},
        },
        "required": ["question", "options", "answer_index", "explanation", "source", "source_url"],
    }}},
    "required": ["questions"],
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
    opts, i, expl, src = q.get("options"), q.get("answer_index"), q.get("explanation"), q.get("source")
    return (isinstance(q.get("question"), str)
            and isinstance(expl, str) and 0 < len(expl.strip()) <= 400  # short explanation required
            and isinstance(src, str) and src.strip() != ""  # every answer needs a source
            and isinstance(opts, list) and 2 <= len(opts) <= 6 and len(set(opts)) == len(opts)
            and isinstance(i, int) and 0 <= i < len(opts))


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


def ask_claude(claude, prompt):
    """Returns the list of questions, or None if the CLI call failed."""
    proc = subprocess.run(
        [claude, "-p", "--model", "haiku", "--output-format", "json", "--json-schema", json.dumps(SCHEMA)],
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
    return out["structured_output"].get("questions") or []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-category", type=int, default=10)
    ap.add_argument("--config", default="quiz_config.md")
    args = ap.parse_args()

    claude = shutil.which("claude")
    if not claude:
        raise SystemExit("`claude` CLI not found: install Claude Code and log in first.")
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
            "only if you are confident it exists, otherwise an empty string. Only write questions you can source."
        )
        if existing:
            prompt += "\n\nThese questions already exist, do not repeat them:\n" + "\n".join(f"- {q}" for q in existing)

        questions = ask_claude(claude, prompt)
        if questions is None:
            print(f"{cat}: failed")
            continue

        rows = []  # built before opening the DB so slow link checks don't lock it for the app
        for q in questions:
            if not valid(q) or q["question"] in existing:
                continue
            correct = q["options"][q["answer_index"]]
            opts = q["options"][:]
            random.shuffle(opts)  # models like to put the right answer first
            url = str(q.get("source_url") or "").strip()
            rows.append((cat, q["question"], json.dumps(opts), opts.index(correct), q["explanation"].strip(),
                         q["source"].strip(), url if link_exists(url) else ""))
        with closing(db()) as con, con:
            con.executemany(
                "INSERT INTO questions(category, question, options, answer_index, explanation, source, source_url)"
                " VALUES (?,?,?,?,?,?,?)", rows)
        print(f"{cat}: added {len(rows)} ({sum(1 for r in rows if r[-1])} with a working link)")


if __name__ == "__main__":
    main()
