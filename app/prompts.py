"""Prompt CRUD: user digest topics with a daily run time ("HH:MM").

Public API (used by downstream tasks T6/T7):
- create_prompt(topic, run_time, enabled=True) -> Prompt
- list_prompts() -> list[Prompt] (ordered by id)
- get_prompt(prompt_id) -> Prompt | None
- update_prompt(prompt_id, topic=None, run_time=None, enabled=None) -> Prompt
    (None fields are left unchanged; calling with no fields toggles enabled)
- delete_prompt(prompt_id) -> None (KeyError if not found)

run_time must match HH:MM with hour 00-23 and minute 00-59; violations
raise ValueError.
"""

import re
from datetime import datetime

from app.db import get_connection
from app.models import Prompt

_RUN_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _validate_run_time(run_time: str) -> None:
    if not _RUN_TIME_RE.match(run_time):
        raise ValueError(f"run_time must be 'HH:MM' (00:00-23:59), got {run_time!r}")


def _row_to_prompt(row) -> Prompt:
    return Prompt(
        id=row["id"],
        topic=row["topic"],
        run_time=row["run_time"],
        enabled=bool(row["enabled"]),
        created_at=row["created_at"],
    )


def create_prompt(topic: str, run_time: str, enabled: bool = True) -> Prompt:
    """Insert a new prompt and return it with its assigned id."""
    _validate_run_time(run_time)
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO prompts (topic, run_time, enabled) VALUES (?, ?, ?)",
            (topic, run_time, int(enabled)),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM prompts WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_prompt(row)


def list_prompts() -> list:
    """Return all prompts ordered by id."""
    with get_connection() as conn:
        rows = conn.execute("SELECT * FROM prompts ORDER BY id").fetchall()
    return [_row_to_prompt(r) for r in rows]


def get_prompt(prompt_id: int):
    """Return the prompt with this id, or None if it does not exist."""
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM prompts WHERE id = ?", (prompt_id,)).fetchone()
    return _row_to_prompt(row) if row is not None else None


def update_prompt(prompt_id: int, topic=None, run_time=None, enabled=None) -> Prompt:
    """Apply the given field changes; unspecified fields stay unchanged.

    If no fields are given, toggles `enabled`. Raises KeyError if the
    prompt does not exist.
    """
    if run_time is not None:
        _validate_run_time(run_time)
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM prompts WHERE id = ?", (prompt_id,)).fetchone()
        if row is None:
            raise KeyError(f"Prompt {prompt_id} not found")
        if topic is None and run_time is None and enabled is None:
            enabled = not bool(row["enabled"])
        new_topic = topic if topic is not None else row["topic"]
        new_run_time = run_time if run_time is not None else row["run_time"]
        new_enabled = enabled if enabled is not None else bool(row["enabled"])
        conn.execute(
            "UPDATE prompts SET topic = ?, run_time = ?, enabled = ? WHERE id = ?",
            (new_topic, new_run_time, int(new_enabled), prompt_id),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM prompts WHERE id = ?", (prompt_id,)).fetchone()
    return _row_to_prompt(row)


def delete_prompt(prompt_id: int) -> None:
    """Delete the prompt; raises KeyError if it does not exist."""
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM prompts WHERE id = ?", (prompt_id,))
        conn.commit()
    if cur.rowcount == 0:
        raise KeyError(f"Prompt {prompt_id} not found")