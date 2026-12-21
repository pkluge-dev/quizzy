import os
import sqlite3

DB_PATH = os.environ.get("DB_PATH", "data/quiz.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS questions(
  id INTEGER PRIMARY KEY, category TEXT NOT NULL, question TEXT NOT NULL,
  options TEXT NOT NULL, answer_index INTEGER NOT NULL, explanation TEXT NOT NULL,
  ups INTEGER NOT NULL DEFAULT 0, downs INTEGER NOT NULL DEFAULT 0, skips INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS plays(
  player TEXT NOT NULL, question_id INTEGER NOT NULL, result TEXT NOT NULL,
  ts DATETIME DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS votes(
  player TEXT NOT NULL, question_id INTEGER NOT NULL, vote TEXT NOT NULL,
  PRIMARY KEY (player, question_id));
"""


def db():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    # Columns added later; ALTER so existing databases keep working (old questions get no source).
    cols = {r[1] for r in con.execute("PRAGMA table_info(questions)")}
    added = {"source": "TEXT NOT NULL DEFAULT ''", "source_url": "TEXT NOT NULL DEFAULT ''",
             "question_de": "TEXT NOT NULL DEFAULT ''", "options_de": "TEXT NOT NULL DEFAULT ''",
             "explanation_de": "TEXT NOT NULL DEFAULT ''",
             "difficulty": "INTEGER NOT NULL DEFAULT 0"}  # 1 easy, 2 medium, 3 hard; 0 = not rated yet
    for col, decl in added.items():
        if col not in cols:
            con.execute(f"ALTER TABLE questions ADD COLUMN {col} {decl}")
    return con
