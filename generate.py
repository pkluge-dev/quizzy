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
        },
        "required": ["question", "options", "answer_index", "explanation"],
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
    opts, i = q.get("options"), q.get("answer_index")
    return (isinstance(q.get("question"), str) and isinstance(q.get("explanation"), str)
            and isinstance(opts, list) and 2 <= len(opts) <= 6 and len(set(opts)) == len(opts)
            and isinstance(i, int) and 0 <= i < len(opts))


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
            "of the correct option. The explanation is 1-3 sentences on why that answer is right, ideally "
            "with an interesting fact. Facts must be accurate and unambiguous: leave out anything you are unsure of."
        )
        if existing:
            prompt += "\n\nThese questions already exist, do not repeat them:\n" + "\n".join(f"- {q}" for q in existing)

        questions = ask_claude(claude, prompt)
        if questions is None:
            print(f"{cat}: failed")
            continue

        added = 0
        with closing(db()) as con, con:
            for q in questions:
                if not valid(q) or q["question"] in existing:
                    continue
                correct = q["options"][q["answer_index"]]
                opts = q["options"][:]
                random.shuffle(opts)  # models like to put the right answer first
                con.execute(
                    "INSERT INTO questions(category, question, options, answer_index, explanation) VALUES (?,?,?,?,?)",
                    (cat, q["question"], json.dumps(opts), opts.index(correct), q["explanation"]),
                )
                added += 1
        print(f"{cat}: added {added}")


if __name__ == "__main__":
    main()
