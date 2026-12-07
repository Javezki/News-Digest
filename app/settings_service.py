"""Settings service: key/value app settings persisted in SQLite.

Public API (used by downstream tasks T2/T3/T7):
- DEFAULTS: dict of known setting keys -> default values.
- get_setting(key) -> str: value or default; KeyError for unknown keys.
- set_setting(key, value) -> None: persist; KeyError for unknown keys.
- get_all_settings() -> dict[str, str]: defaults overlaid with stored values.
- aggressiveness_caps() -> {max_results, max_keep, max_iterations}: caps for
  the stored search_aggressiveness level; unknown values fall back to medium.

Known keys: searxng_url, openai_api_key, openai_base_url, chat_model,
embedding_model, search_aggressiveness.
"""

from app.db import get_connection

DEFAULTS = {
    "searxng_url": "http://localhost:8080",
    "openai_api_key": "",
    "openai_base_url": "",
    "chat_model": "",
    "embedding_model": "",
    "search_aggressiveness": "medium",
}

# Single source of truth for search_aggressiveness level -> pipeline caps.
# medium mirrors the pre-existing call-site defaults (20/12/3).
_AGGRESSIVENESS_CAPS = {
    "low": {"max_results": 10, "max_keep": 8, "max_iterations": 2},
    "medium": {"max_results": 20, "max_keep": 12, "max_iterations": 3},
    "high": {"max_results": 40, "max_keep": 20, "max_iterations": 5},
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


def aggressiveness_caps() -> dict:
    """Return the pipeline caps for the stored search_aggressiveness level.

    Unknown stored values are tolerated: they degrade to medium so a bad
    value never crashes a digest run.
    """
    level = get_setting("search_aggressiveness")
    return dict(_AGGRESSIVENESS_CAPS.get(level, _AGGRESSIVENESS_CAPS["medium"]))