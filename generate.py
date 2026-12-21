"""Generate quiz questions with Claude Haiku from quiz_config.md and add them to the database.

Usage: python generate.py [--per-category 10] [--config quiz_config.md]
Needs ANTHROPIC_API_KEY in the environment.
"""
import argparse
import json
import random
from contextlib import closing

import anthropic
from pydantic import BaseModel

from app.main import db


class Question(BaseModel):
    question: str
    options: list[str]
    answer_index: int
    explanation: str


class Batch(BaseModel):
    questions: list[Question]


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
    return 2 <= len(q.options) <= 6 and len(set(q.options)) == len(q.options) and 0 <= q.answer_index < len(q.options)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-category", type=int, default=10)
    ap.add_argument("--config", default="quiz_config.md")
    args = ap.parse_args()

    with open(args.config, encoding="utf-8") as f:
        directions, cats = parse_config(f.read())
    if not cats:
        raise SystemExit("No categories found: add '- Category' lines under a '# Categories' heading.")

    client = anthropic.Anthropic()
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

        try:
            resp = client.messages.parse(
                model="claude-haiku-5-5",
                max_tokens=16000,
                messages=[{"role": "user", "content": prompt}],
                output_format=Batch,
            )
        except (anthropic.APIError, ValueError) as e:
            print(f"{cat}: failed ({e})")
            continue
        if resp.stop_reason == "refusal" or resp.parsed_output is None:
            print(f"{cat}: no usable output (stop_reason={resp.stop_reason})")
            continue

        added = 0
        with closing(db()) as con, con:
            for q in resp.parsed_output.questions:
                if not valid(q) or q.question in existing:
                    continue
                correct = q.options[q.answer_index]
                opts = q.options[:]
                random.shuffle(opts)  # models like to put the right answer first
                con.execute(
                    "INSERT INTO questions(category, question, options, answer_index, explanation) VALUES (?,?,?,?,?)",
                    (cat, q.question, json.dumps(opts), opts.index(correct), q.explanation),
                )
                added += 1
        print(f"{cat}: added {added}")


if __name__ == "__main__":
    main()
