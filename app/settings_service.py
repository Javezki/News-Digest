"""Settings service: key/value app settings persisted in SQLite.

Public API (used by downstream tasks T2/T3/T7):
- DEFAULTS: dict of known setting keys -> default values.
- get_setting(key) -> str: value or default; KeyError for unknown keys.
- set_setting(key, value) -> None: persist; KeyError for unknown keys.
- get_all_settings() -> dict[str, str]: defaults overlaid with stored values.

Known keys: searxng_url, openai_api_key, openai_base_url, chat_model,
embedding_model.
"""

from app.db import get_connection

DEFAULTS = {
    "searxng_url": "http://localhost:8080",
    "openai_api_key": "",
    "openai_base_url": "",
    "chat_model": "",
    "embedding_model": "",
}


def _validate(key: str) -> None:
    if key not in DEFAULTS:
        raise KeyError(f"Unknown setting key: {key!r}")


def get_setting(key: str) -> str:
    """Return the stored value for key, or its default if never set."""
    _validate(key)
    with get_connection() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is not None:
        return row["value"]
    return DEFAULTS[key]


def set_setting(key: str, value: str) -> None:
    """Persist value for key, overwriting any existing value."""
    _validate(key)
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )
        conn.commit()


def get_all_settings() -> dict:
    """Return all known settings: defaults overlaid with stored values."""
    with get_connection() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    result = dict(DEFAULTS)
    result.update({row["key"]: row["value"] for row in rows if row["key"] in DEFAULTS})
    return result