"""SQLite data layer (stdlib sqlite3).

Public API (used by downstream tasks T2-T7):
- get_db_path() -> str: resolved DB file path (env NEWS_DB or ./news.db).
- get_connection() -> sqlite3.Connection: fresh connection with row factory.
- init_db() -> None: create all tables if missing (idempotent).

Every call opens a fresh connection so data is always read from disk;
callers are responsible for committing writes.
"""

import os
import sqlite3
from pathlib import Path

DEFAULT_DB_FILENAME = "news.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS prompts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL,
    run_time TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS summaries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_id INTEGER NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
    generated_at TEXT NOT NULL DEFAULT (datetime('now')),
    content TEXT NOT NULL,
    agreed_claims_json TEXT NOT NULL DEFAULT '[]',
    sources_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT NOT NULL UNIQUE,
    bias_json TEXT NOT NULL DEFAULT '{}',
    excluded INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_id INTEGER NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL DEFAULT (datetime('now')),
    status TEXT NOT NULL,
    log TEXT NOT NULL DEFAULT ''
);
"""


def get_db_path() -> str:
    """Return the DB file path: env NEWS_DB, else news.db in the repo root."""
    env = os.environ.get("NEWS_DB")
    if env:
        return env
    repo_root = Path(__file__).resolve().parent.parent
    return str(repo_root / DEFAULT_DB_FILENAME)


def get_connection() -> sqlite3.Connection:
    """Open a fresh connection with dict-like row access and FK enforcement."""
    conn = sqlite3.connect(get_db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Apply guarded schema migrations for pre-existing DB files."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(summaries)")}
    if columns and "sources_json" not in columns:
        conn.execute(
            "ALTER TABLE summaries ADD COLUMN sources_json TEXT NOT NULL DEFAULT '[]'"
        )
        conn.commit()


def init_db() -> None:
    """Create all tables if they do not exist (safe to call repeatedly)."""
    with get_connection() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)