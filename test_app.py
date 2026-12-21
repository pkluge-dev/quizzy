"""Self-check: python test_app.py (uses a throwaway database)."""
import json
import os
import tempfile

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")

from fastapi.testclient import TestClient  # noqa: E402

from app.db import db  # noqa: E402
from app.main import app  # noqa: E402
from generate import parse_config, valid  # noqa: E402

c = TestClient(app)

assert c.get("/api/question?player=a").status_code == 404  # empty db

with db() as con:
    for i in range(2):
        con.execute("INSERT INTO questions(category, question, options, answer_index, explanation) VALUES (?,?,?,?,?)",
                    ("Cat", f"Q{i}", json.dumps(["x", "y"]), 1, "because"))

q = c.get("/api/question?player=a").json()
assert set(q) == {"id", "category", "question", "options"}  # answer not leaked
r = c.post("/api/answer", json={"player": "a", "question_id": q["id"], "choice": 1}).json()
assert r["correct"] and r["answer_index"] == 1 and r["explanation"] == "because"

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

# history: newest first, with the correct answer
h = c.get("/api/history?player=a").json()
assert [x["result"] for x in h] == ["skip", "right"] and h[1]["answer"] == "y"
assert c.get("/api/history?player=nobody").json() == []

# category filter
with db() as con:
    con.execute("INSERT INTO questions(category, question, options, answer_index, explanation) VALUES (?,?,?,?,?)",
                ("Other", "O1", json.dumps(["x", "y"]), 0, "e"))
assert c.get("/api/categories").json() == ["Cat", "Other"]
assert all(c.get("/api/question?player=b&category=Other").json()["category"] == "Other" for _ in range(10))
assert c.get("/api/question?player=b&category=Nope").status_code == 404

d, cats = parse_config("# Directions\nBe fun.\n# Categories\n- Geo\n- Music\n")
assert cats == ["Geo", "Music"] and "Be fun." in d and "Geo" not in d

good = {"question": "Q", "options": ["a", "b", "c"], "answer_index": 2, "explanation": "e"}
assert valid(good)
assert not valid({**good, "answer_index": 3}) and not valid({**good, "options": ["a", "a"]}) and not valid({"question": "Q"})

assert c.get("/").status_code == 200
print("ok")
