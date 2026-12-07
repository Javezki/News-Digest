"""Regression test: init_db() must migrate pre-existing DBs that lack
summaries.sources_json (added after the first release)."""

import sqlite3

from app.db import get_db_path, init_db


def _columns(table: str) -> set:
    conn = sqlite3.connect(get_db_path())
    try:
        return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    finally:
        conn.close()


def test_init_db_adds_missing_sources_json_column(db_path):
    # Simulate an old DB: summaries table without sources_json.
    conn = sqlite3.connect(get_db_path())
    conn.execute("DROP TABLE summaries")
    conn.execute(
        """CREATE TABLE summaries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prompt_id INTEGER NOT NULL REFERENCES prompts(id) ON DELETE CASCADE,
            generated_at TEXT NOT NULL DEFAULT (datetime('now')),
            content TEXT NOT NULL,
            agreed_claims_json TEXT NOT NULL DEFAULT '[]'
        )"""
    )
    conn.commit()
    conn.close()
    assert "sources_json" not in _columns("summaries")

    init_db()  # must not raise and must add the column

    assert "sources_json" in _columns("summaries")


def test_init_db_idempotent_on_current_schema(db_path):
    init_db()
    init_db()
    assert "sources_json" in _columns("summaries")