import json
import os
import random
import sqlite3
from contextlib import closing
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

DB_PATH = os.environ.get("DB_PATH", "data/quiz.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS questions(
  id INTEGER PRIMARY KEY, category TEXT NOT NULL, question TEXT NOT NULL,
  options TEXT NOT NULL, answer_index INTEGER NOT NULL, explanation TEXT NOT NULL,
  ups INTEGER NOT NULL DEFAULT 0, downs INTEGER NOT NULL DEFAULT 0, skips INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS plays(
  player TEXT NOT NULL, question_id INTEGER NOT NULL, result TEXT NOT NULL,
  ts DATETIME DEFAULT CURRENT_TIMESTAMP);
"""


def db():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def weight(q, cat_score):
    # Votes are shared by everyone: liked questions/categories come up more, disliked/skipped less.
    q_w = min(3, max(0.1, 1 + 0.5 * (q["ups"] - q["downs"]) - 0.25 * q["skips"]))
    c_w = min(3, max(0.2, 1 + 0.1 * cat_score))
    return q_w * c_w


app = FastAPI()


@app.get("/api/categories")
def categories():
    with closing(db()) as con:
        return [r[0] for r in con.execute("SELECT DISTINCT category FROM questions ORDER BY category")]


@app.get("/api/question")
def question(player: str = Query(..., min_length=1, max_length=40), category: list[str] = Query([])):
    def chosen(rows):  # no categories chosen = all categories
        return [r for r in rows if not category or r["category"] in category]

    with closing(db()) as con:
        rows = chosen(con.execute(
            "SELECT * FROM questions WHERE id NOT IN (SELECT question_id FROM plays WHERE player=?)", (player,)
        ).fetchall())
        if not rows:  # player has seen everything: allow repeats
            rows = chosen(con.execute("SELECT * FROM questions").fetchall())
        if not rows:
            raise HTTPException(404, "No questions here yet - run generate.py or pick other categories")
        cats = dict(con.execute(
            "SELECT category, SUM(ups) - SUM(downs) - 0.5 * SUM(skips) FROM questions GROUP BY category"
        ).fetchall())
    q = random.choices(rows, weights=[weight(r, cats[r["category"]]) for r in rows])[0]
    return {"id": q["id"], "category": q["category"], "question": q["question"], "options": json.loads(q["options"])}


@app.get("/api/history")
def history(player: str = Query(..., min_length=1, max_length=40)):
    with closing(db()) as con:
        rows = con.execute(
            "SELECT q.category, q.question, q.options, q.answer_index, q.explanation, p.result"
            " FROM plays p JOIN questions q ON q.id = p.question_id WHERE p.player=? ORDER BY p.rowid DESC LIMIT 5",
            (player,),
        ).fetchall()
    return [{"category": r["category"], "question": r["question"], "answer": json.loads(r["options"])[r["answer_index"]],
             "explanation": r["explanation"], "result": r["result"]} for r in rows]


class Answer(BaseModel):
    player: str = Field(min_length=1, max_length=40)
    question_id: int
    choice: int


@app.post("/api/answer")
def answer(a: Answer):
    with closing(db()) as con, con:
        q = con.execute("SELECT * FROM questions WHERE id=?", (a.question_id,)).fetchone()
        if not q:
            raise HTTPException(404, "Unknown question")
        correct = a.choice == q["answer_index"]
        con.execute("INSERT INTO plays(player, question_id, result) VALUES (?,?,?)",
                    (a.player, a.question_id, "right" if correct else "wrong"))
    return {"correct": correct, "answer_index": q["answer_index"], "explanation": q["explanation"]}


class Vote(BaseModel):
    player: str = Field(min_length=1, max_length=40)
    question_id: int
    vote: Literal["up", "down", "skip"]


@app.post("/api/vote")
def vote(v: Vote):
    col = {"up": "ups", "down": "downs", "skip": "skips"}[v.vote]
    with closing(db()) as con, con:
        if con.execute(f"UPDATE questions SET {col} = {col} + 1 WHERE id=?", (v.question_id,)).rowcount == 0:
            raise HTTPException(404, "Unknown question")
        if v.vote == "skip":  # so the skipped question isn't served to this player again
            con.execute("INSERT INTO plays(player, question_id, result) VALUES (?,?,'skip')", (v.player, v.question_id))
    return {"ok": True}


app.mount("/", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "static"), html=True))
