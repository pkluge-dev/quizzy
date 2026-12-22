"""Self-check: python test_app.py (uses a throwaway database)."""
import json
import os
import tempfile

import sqlite3  # noqa: E402

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")

# a database from before the source columns existed must keep working
old = sqlite3.connect(os.environ["DB_PATH"])
old.execute("CREATE TABLE questions(id INTEGER PRIMARY KEY, category TEXT NOT NULL, question TEXT NOT NULL,"
            " options TEXT NOT NULL, answer_index INTEGER NOT NULL, explanation TEXT NOT NULL,"
            " ups INTEGER NOT NULL DEFAULT 0, downs INTEGER NOT NULL DEFAULT 0, skips INTEGER NOT NULL DEFAULT 0)")
old.close()

from fastapi.testclient import TestClient  # noqa: E402

from app.db import db  # noqa: E402
from app.main import GENERATE_REQUEST, GENERATE_RUNNING, app, level_chances, pick_level  # noqa: E402
from generate import is_duplicate, keywords, link_exists, parse_config, valid  # noqa: E402

c = TestClient(app)

assert c.get("/api/question?player=a").status_code == 404  # empty db

with db() as con:
    for i in range(2):
        con.execute("INSERT INTO questions(category, question, options, answer_index, explanation, source, source_url)"
                    " VALUES (?,?,?,?,?,?,?)", ("Cat", f"Q{i}", json.dumps(["x", "y"]), 1, "because", "Britannica", ""))

q = c.get("/api/question?player=a").json()
assert set(q) == {"id", "category", "difficulty", "text"} and set(q["text"]["en"]) == {"question", "options"}  # answer not leaked
r = c.post("/api/answer", json={"player": "a", "question_id": q["id"], "choice": 1}).json()
assert r["correct"] and r["answer_index"] == 1 and r["explanation"]["en"] == "because" and r["source"] == "Britannica"

# answered question isn't served again; after skipping the other one, repeats are allowed
q2 = c.get("/api/question?player=a").json()
assert q2["id"] != q["id"]
assert c.post("/api/vote", json={"player": "a", "question_id": q2["id"], "vote": "skip"}).json()["ok"]
assert c.get("/api/question?player=a").status_code == 200

assert c.post("/api/vote", json={"player": "a", "question_id": q["id"], "vote": "up"}).status_code == 200
assert c.post("/api/vote", json={"player": "a", "question_id": 999, "vote": "up"}).status_code == 404
assert c.post("/api/vote", json={"player": "a", "question_id": q["id"], "vote": "evil"}).status_code == 422
with db() as con:
    assert con.execute("SELECT ups FROM questions WHERE id=?", (q["id"],)).fetchone()[0] == 1


def thumbs(qid):
    with db() as con:
        return tuple(con.execute("SELECT ups, downs FROM questions WHERE id=?", (qid,)).fetchone())


# changing a vote moves it; voting again doesn't double count; "none" takes it back
c.post("/api/vote", json={"player": "a", "question_id": q["id"], "vote": "up"})
assert thumbs(q["id"]) == (1, 0)
c.post("/api/vote", json={"player": "a", "question_id": q["id"], "vote": "down"})
assert thumbs(q["id"]) == (0, 1)
c.post("/api/vote", json={"player": "z", "question_id": q["id"], "vote": "down"})
assert thumbs(q["id"]) == (0, 2)
c.post("/api/vote", json={"player": "a", "question_id": q["id"], "vote": "none"})
assert thumbs(q["id"]) == (0, 1)
c.post("/api/vote", json={"player": "z", "question_id": q["id"], "vote": "none"})
c.post("/api/vote", json={"player": "a", "question_id": q["id"], "vote": "up"})  # leave as before for later checks
assert thumbs(q["id"]) == (1, 0)

# history: newest first, with the correct answer
h = c.get("/api/history?player=a").json()
assert [x["result"] for x in h] == ["skip", "right"] and h[1]["text"]["en"]["answer"] == "y"
assert c.get("/api/history?player=nobody").json() == []

# reset: only this player's answered questions are forgotten; shared votes stay
c.post("/api/answer", json={"player": "r", "question_id": q["id"], "choice": 0})
assert c.post("/api/reset", json={"player": "r"}).json()["ok"]
assert c.get("/api/history?player=r").json() == [] and len(c.get("/api/history?player=a").json()) == 2
assert thumbs(q["id"]) == (1, 0)

# counter: distinct questions this player answered or skipped, of all questions
assert c.get("/api/stats?player=a").json() == {"done": 2, "total": 2}
assert c.get("/api/stats?player=r").json() == {"done": 0, "total": 2}

# generate: leaves one request for the host; a second tap while one is pending or running is refused
assert c.get("/api/generate").json() == {"busy": False}
assert c.post("/api/generate").json() == {"busy": True}
assert c.post("/api/generate").status_code == 409
os.rename(GENERATE_REQUEST, GENERATE_RUNNING)  # what the host script does
assert c.post("/api/generate").status_code == 409 and c.get("/api/generate").json() == {"busy": True}
os.remove(GENERATE_RUNNING)
assert c.get("/api/generate").json() == {"busy": False}

# category filter
with db() as con:
    con.execute("INSERT INTO questions(category, question, options, answer_index, explanation) VALUES (?,?,?,?,?)",
                ("Other", "O1", json.dumps(["x", "y"]), 0, "e"))
assert c.get("/api/categories").json() == ["Cat", "Other"]
assert all(c.get("/api/question?player=b&category=Other").json()["category"] == "Other" for _ in range(10))
assert c.get("/api/question?player=b&category=Nope").status_code == 404

# languages: both in one response; German falls back to English when missing
with db() as con:
    con.execute("INSERT INTO questions(category, question, options, answer_index, explanation,"
                " question_de, options_de, explanation_de) VALUES (?,?,?,?,?,?,?,?)",
                ("Bi", "Which?", json.dumps(["yes", "no"]), 0, "because", "Welche?", json.dumps(["ja", "nein"]), "weil"))
bi = c.get("/api/question?player=c&category=Bi").json()
assert bi["text"]["de"] == {"question": "Welche?", "options": ["ja", "nein"]} and bi["text"]["en"]["question"] == "Which?"
assert c.get("/api/question?player=c&category=Other").json()["text"]["de"]["question"] == "O1"  # fallback
r = c.post("/api/answer", json={"player": "c", "question_id": bi["id"], "choice": 0}).json()
assert r["correct"] and r["explanation"] == {"en": "because", "de": "weil"}
assert c.get("/api/history?player=c").json()[0]["text"]["de"]["answer"] == "ja"

# difficulty slider: % chance of a hard question, the rest moving from easy to medium
for h in (0, 0.3, 0.5, 1):
    assert abs(sum(level_chances(h).values()) - 1) < 1e-9
assert level_chances(0) == {1: 1, 2: 0, 3: 0} and level_chances(1)[3] == 1
assert pick_level({3}, 0) == 3  # nothing easy left: take what's there
assert pick_level({1, 3}, 0.5) in (1, 3) and pick_level({2, 3}, 0) == 2  # nearest to "easy"

with db() as con:
    for level in (1, 2, 3):
        con.execute("INSERT INTO questions(category, question, options, answer_index, explanation, difficulty)"
                    " VALUES (?,?,?,?,?,?)", ("Lvl", f"L{level}", json.dumps(["x", "y"]), 0, "e", level))


def draws(hard):
    picks = [c.get(f"/api/question?player=d&category=Lvl&hard={hard}").json()["difficulty"] for _ in range(300)]
    return [picks.count(lvl) for lvl in (1, 2, 3)]


assert draws(0) == [300, 0, 0] and draws(100) == [0, 0, 300]
easy, medium, hard = draws(50)  # expected 25% / 25% / 50%
assert 105 < hard < 195 and easy > 40 and medium > 40, (easy, medium, hard)
assert c.get("/api/question?player=d&hard=101").status_code == 422
assert c.get("/api/question?player=d&category=Lvl").status_code == 200  # default: 30%

d, cats = parse_config("# Directions\nBe fun.\n# Categories\n- Geo\n- Music\n")
assert cats == ["Geo", "Music"] and "Be fun." in d and "Geo" not in d

good = {"question": "Q", "options": ["a", "b", "c"], "answer_index": 2, "explanation": "e", "source": "NASA",
        "question_de": "F", "options_de": ["a", "b", "c"], "explanation_de": "e", "difficulty": 3}
assert valid(good)
assert not valid({**good, "difficulty": 0}) and not valid({**good, "difficulty": "hard"})
assert not valid({**good, "options_de": ["a", "b"]}) and not valid({**good, "question_de": ""})
assert not valid({**good, "answer_index": 3}) and not valid({**good, "options": ["a", "a"]}) and not valid({"question": "Q"})
assert not valid({**good, "source": " "}) and not valid({**good, "explanation": "x" * 401})
seen = [keywords("Which lake holds about 20% of the world's unfrozen fresh water? Lake Baikal"),
        keywords("What is the capital of Australia? Canberra")]
assert is_duplicate("Lake Baikal contains roughly what share of Earth's unfrozen fresh water? About 20%", seen)
assert not is_duplicate("What is the capital of Canada? Ottawa", seen)
assert not is_duplicate("What is the deepest lake on Earth? Lake Baikal", seen)  # same answer, other fact
assert not is_duplicate("How many Olympic gold medals did Usain Bolt win? 8",
                        [keywords("How many Olympic gold medals did Michael Phelps win? 23")])
assert not link_exists("") and not link_exists("javascript:alert(1)") and not link_exists("http://example.com")

assert c.get("/").status_code == 200
health = c.get("/api/health").json()
assert health["ok"] and health["version"] == os.environ.get("GIT_SHA", "dev")
print("ok")
