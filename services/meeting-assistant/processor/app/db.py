"""Plain SQLite: one connection per use, WAL mode, no ORM."""
from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .config import cfg

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings(
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  source TEXT NOT NULL,              -- tab | upload | bot
  status TEXT NOT NULL,              -- created | recording | splitting | finalizing | summarizing | done | failed
  glossary TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL,
  finished_at REAL,
  duration_sec REAL NOT NULL DEFAULT 0,
  rev INTEGER NOT NULL DEFAULT 0,
  summary TEXT,                      -- JSON
  note TEXT,
  source_file TEXT
);
CREATE TABLE IF NOT EXISTS chunks(
  meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  idx INTEGER NOT NULL,
  status TEXT NOT NULL,              -- queued | processing | done | error
  raw_path TEXT,
  path TEXT,
  start_sec REAL NOT NULL DEFAULT 0,
  duration_sec REAL,
  engine TEXT,                       -- gemini | caption | whisper | silent
  stats TEXT,                        -- JSON
  error TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  updated_at REAL NOT NULL,
  PRIMARY KEY(meeting_id, idx)
);
CREATE TABLE IF NOT EXISTS utterances(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  chunk_idx INTEGER NOT NULL,
  t REAL NOT NULL,
  speaker TEXT NOT NULL,
  text TEXT NOT NULL,
  source TEXT NOT NULL,              -- gemini | caption | whisper
  caption_text TEXT
);
CREATE INDEX IF NOT EXISTS ix_utt ON utterances(meeting_id, t, id);
CREATE TABLE IF NOT EXISTS captions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
  t REAL NOT NULL,
  t_end REAL,
  speaker TEXT NOT NULL,
  text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_cap ON captions(meeting_id, t);
CREATE TABLE IF NOT EXISTS usage(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  meeting_id TEXT,
  kind TEXT,
  chunk_idx INTEGER,
  model TEXT,
  prompt_tokens INTEGER,
  output_tokens INTEGER,
  latency_s REAL,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS orgs(
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  created_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_org_name ON orgs(lower(name));
CREATE TABLE IF NOT EXISTS glossary_terms(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  org_id TEXT NOT NULL REFERENCES orgs(id) ON DELETE CASCADE,
  term TEXT NOT NULL,
  aliases TEXT NOT NULL DEFAULT '[]',   -- JSON: common mishearings
  kind TEXT NOT NULL DEFAULT 'term',    -- name | term | abbreviation | product
  note TEXT NOT NULL DEFAULT '',
  auto INTEGER NOT NULL DEFAULT 0,      -- 1: aliases are replaced automatically, no LLM
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_term ON glossary_terms(org_id, lower(term));
"""


def db_path() -> Path:
    return cfg().data_dir / "meetings.db"


def meeting_dir(mid: str) -> Path:
    return cfg().data_dir / "meetings" / mid


@contextmanager
def conn():
    c = sqlite3.connect(db_path(), timeout=30, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA busy_timeout=30000")
    try:
        yield c
    finally:
        c.close()


@contextmanager
def tx(c: sqlite3.Connection):
    c.execute("BEGIN IMMEDIATE")
    try:
        yield c
    except BaseException:
        c.execute("ROLLBACK")
        raise
    else:
        c.execute("COMMIT")


def bump(c: sqlite3.Connection, mid: str) -> None:
    c.execute("UPDATE meetings SET rev=rev+1, updated_at=? WHERE id=?", (time.time(), mid))


def init() -> None:
    (cfg().data_dir / "meetings").mkdir(parents=True, exist_ok=True)
    with conn() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        # migration: org_id column on meetings (older databases do not have it)
        if "org_id" not in {r["name"] for r in c.execute("PRAGMA table_info(meetings)").fetchall()}:
            c.execute("ALTER TABLE meetings ADD COLUMN org_id TEXT")
        c.execute("CREATE INDEX IF NOT EXISTS ix_meet_org ON meetings(org_id)")
        # migration: per-meeting summary focus (free text from the user; empty = general summary)
        if "summary_focus" not in {r["name"] for r in c.execute("PRAGMA table_info(meetings)").fetchall()}:
            c.execute("ALTER TABLE meetings ADD COLUMN summary_focus TEXT NOT NULL DEFAULT ''")
        # recovery after a restart: interrupted jobs are repeated
        c.execute("UPDATE chunks SET status='queued' WHERE status='processing'")
        c.execute("UPDATE meetings SET status='finalizing' WHERE status='summarizing'")
