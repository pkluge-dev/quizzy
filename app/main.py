import json
import os
import random
from contextlib import closing
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.db import DB_PATH, db


def weight(q, cat_score):
    # Votes are shared by everyone: liked questions/categories come up more, disliked/skipped less.
    q_w = min(3, max(0.1, 1 + 0.5 * (q["ups"] - q["downs"]) - 0.25 * q["skips"]))
    c_w = min(3, max(0.2, 1 + 0.1 * cat_score))
    return q_w * c_w


def level_chances(hard):
    """The slider value `hard` (0..1) is the chance of a hard question; the rest moves gradually from
    all-easy to medium: easy (1-h)^2, medium h(1-h), hard h. Sums to 1."""
    return {1: (1 - hard) ** 2, 2: hard * (1 - hard), 3: hard}


def pick_level(available, hard):
    """Draws a difficulty level among those that still have questions. If none of the wanted levels has
    any left, takes the available level closest to the slider (0% = easy, 100% = hard)."""
    chances = level_chances(hard)
    wanted = [lvl for lvl in available if chances[lvl] > 0]
    if not wanted:
        return min(available, key=lambda lvl: abs(lvl - (1 + 2 * hard)))
    return random.choices(wanted, weights=[chances[lvl] for lvl in wanted])[0]


LANGS = ("en", "de")


def localized(q, lang):
    """(question, options, explanation) in the wanted language; English if no German version exists."""
    if lang == "de" and q["question_de"]:
        return q["question_de"], json.loads(q["options_de"]), q["explanation_de"]
    return q["question"], json.loads(q["options"]), q["explanation"]


VERSION = os.environ.get("GIT_SHA", "dev")  # baked in at build time by deploy/update.sh

app = FastAPI()


@app.get("/api/health")
def health():
    return {"ok": True, "version": VERSION}


@app.get("/api/categories")
def categories():
    with closing(db()) as con:
        return [r[0] for r in con.execute("SELECT DISTINCT category FROM questions ORDER BY category")]


@app.get("/api/question")
def question(player: str = Query(..., min_length=1, max_length=40), category: list[str] = Query([]),
             hard: int = Query(30, ge=0, le=100)):  # % chance of a hard question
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
    # First the difficulty level (slider), then a question at that level (votes and categories).
    level = pick_level({r["difficulty"] or 2 for r in rows}, hard / 100)  # unrated counts as medium
    rows = [r for r in rows if (r["difficulty"] or 2) == level]
    q = random.choices(rows, weights=[weight(r, cats[r["category"]]) for r in rows])[0]
    # Both languages at once so the frontend can switch without changing the question.
    text = {}
    for lang in LANGS:
        question_text, options, _ = localized(q, lang)
        text[lang] = {"question": question_text, "options": options}
    return {"id": q["id"], "category": q["category"], "difficulty": q["difficulty"], "text": text}


@app.get("/api/history")
def history(player: str = Query(..., min_length=1, max_length=40)):
    with closing(db()) as con:
        rows = con.execute(
            "SELECT q.*, p.result FROM plays p JOIN questions q ON q.id = p.question_id"
            " WHERE p.player=? ORDER BY p.rowid DESC LIMIT 5",
            (player,),
        ).fetchall()
    out = []
    for r in rows:
        text = {}
        for lang in LANGS:
            question_text, options, explanation = localized(r, lang)
            text[lang] = {"question": question_text, "answer": options[r["answer_index"]], "explanation": explanation}
        out.append({"category": r["category"], "text": text, "source": r["source"], "source_url": r["source_url"],
                    "result": r["result"]})
    return out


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
    return {"correct": correct, "answer_index": q["answer_index"],
            "explanation": {lang: localized(q, lang)[2] for lang in LANGS},
            "source": q["source"], "source_url": q["source_url"]}


@app.get("/api/stats")
def stats(player: str = Query(..., min_length=1, max_length=40)):
    with closing(db()) as con:
        done = con.execute("SELECT COUNT(DISTINCT question_id) FROM plays WHERE player=?", (player,)).fetchone()[0]
        total = con.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
    return {"done": done, "total": total}


# The Claude CLI and its login live on the host, not in this container: the app only leaves a request file
# in data/, and deploy/generate-requests.sh (cron on the host) runs generate.py and marks it running.
GENERATE_REQUEST = os.path.join(os.path.dirname(DB_PATH), "generate-request")
GENERATE_RUNNING = os.path.join(os.path.dirname(DB_PATH), "generate.running")


def generating():
    return os.path.exists(GENERATE_REQUEST) or os.path.exists(GENERATE_RUNNING)


@app.get("/api/generate")
def generate_status():
    return {"busy": generating()}


@app.post("/api/generate")
def generate():
    # One run at a time, 100 questions each, so a stray tap can't burn through the Claude usage limit.
    try:
        if os.path.exists(GENERATE_RUNNING):
            raise FileExistsError
        with open(GENERATE_REQUEST, "x") as f:
            f.write("100")
    except FileExistsError:
        raise HTTPException(409, "Already adding questions")
    return {"busy": True}


class Player(BaseModel):
    player: str = Field(min_length=1, max_length=40)


@app.post("/api/reset")
def reset(p: Player):
    # Forgets which questions this player has seen (and so their history); shared votes stay.
    with closing(db()) as con, con:
        con.execute("DELETE FROM plays WHERE player=?", (p.player,))
    return {"ok": True}


class Vote(BaseModel):
    player: str = Field(min_length=1, max_length=40)
    question_id: int
    vote: Literal["up", "down", "none", "skip"]  # "none" takes back a 👍/👎


THUMB_COLS = {"up": "ups", "down": "downs"}


@app.post("/api/vote")
def vote(v: Vote):
    with closing(db()) as con, con:
        if not con.execute("SELECT 1 FROM questions WHERE id=?", (v.question_id,)).fetchone():
            raise HTTPException(404, "Unknown question")
        if v.vote == "skip":  # so the skipped question isn't served to this player again
            con.execute("UPDATE questions SET skips = skips + 1 WHERE id=?", (v.question_id,))
            con.execute("INSERT INTO plays(player, question_id, result) VALUES (?,?,'skip')", (v.player, v.question_id))
            return {"ok": True}
        # One 👍/👎 per player and question: changing it moves the count instead of adding another.
        prev = con.execute("SELECT vote FROM votes WHERE player=? AND question_id=?",
                           (v.player, v.question_id)).fetchone()
        if prev:
            col = THUMB_COLS[prev[0]]
            con.execute(f"UPDATE questions SET {col} = {col} - 1 WHERE id=?", (v.question_id,))
            con.execute("DELETE FROM votes WHERE player=? AND question_id=?", (v.player, v.question_id))
        if v.vote in THUMB_COLS:
            col = THUMB_COLS[v.vote]
            con.execute(f"UPDATE questions SET {col} = {col} + 1 WHERE id=?", (v.question_id,))
            con.execute("INSERT INTO votes(player, question_id, vote) VALUES (?,?,?)", (v.player, v.question_id, v.vote))
    return {"ok": True}


app.mount("/", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "static"), html=True))
