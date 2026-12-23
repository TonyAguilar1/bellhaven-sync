"""SQLite memory: every proposal and the decision made on it."""
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
  id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, kind TEXT, title TEXT, confidence TEXT,
  grp TEXT, body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', reason TEXT DEFAULT '',
  created_id TEXT DEFAULT '', error TEXT DEFAULT '', created_at TEXT, decided_at TEXT);
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, at TEXT, locations INTEGER, summary TEXT, matches TEXT);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path=None):
    path = path or config.DB_PATH
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def save_run(db, proposals, matches, locations):
    """Adds new proposals. Decided ones (approved or rejected) are never reopened."""
    counts = {"new": 0, "still_pending": 0, "already_decided": 0, "withdrawn": 0}
    seen = set()
    with db:
        for p in proposals:
            seen.add(p["fingerprint"])
            body = json.dumps({k: p[k] for k in ("evidence", "steps", "snapshot")})
            row = db.execute("SELECT id, status FROM proposals WHERE fingerprint=?", (p["fingerprint"],)).fetchone()
            if row is None:
                db.execute("INSERT INTO proposals (fingerprint,kind,title,confidence,grp,body,created_at) "
                           "VALUES (?,?,?,?,?,?,?)",
                           (p["fingerprint"], p["kind"], p["title"], p["confidence"], p["group"], body, now()))
                counts["new"] += 1
            elif row["status"] in ("approved", "rejected"):
                counts["already_decided"] += 1
            else:  # pending, failed or withdrawn: refresh the evidence, keep it in the queue
                status = "pending" if row["status"] == "withdrawn" else row["status"]
                db.execute("UPDATE proposals SET body=?, title=?, confidence=?, status=? WHERE id=?",
                           (body, p["title"], p["confidence"], status, row["id"]))
                counts["still_pending"] += 1
        # An undecided proposal that no longer applies leaves the queue. Half-finished ones stay.
        for row in db.execute("SELECT id, fingerprint FROM proposals WHERE status IN ('pending','failed') "
                              "AND created_id=''").fetchall():
            if row["fingerprint"] not in seen:
                db.execute("UPDATE proposals SET status='withdrawn' WHERE id=?", (row["id"],))
                counts["withdrawn"] += 1
        db.execute("INSERT INTO runs (at,locations,summary,matches) VALUES (?,?,?,?)",
                   (now(), locations, json.dumps(counts), json.dumps(matches)))
    return counts


def last_run(db):
    return db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()


def get(db, pid):
    row = db.execute("SELECT * FROM proposals WHERE id=?", (pid,)).fetchone()
    return {**dict(row), **json.loads(row["body"])} if row else None


def listing(db, *statuses):
    marks = ",".join("?" * len(statuses))
    order = "decided_at DESC" if "approved" in statuses else "kind='cosmetic', id"  # optional items last
    rows = db.execute(f"SELECT * FROM proposals WHERE status IN ({marks}) ORDER BY {order}", statuses)
    return [{**dict(r), **json.loads(r["body"])} for r in rows]


def set_fields(db, pid, **fields):
    with db:
        db.execute(f"UPDATE proposals SET {','.join(k + '=?' for k in fields)} WHERE id=?",
                   (*fields.values(), pid))
