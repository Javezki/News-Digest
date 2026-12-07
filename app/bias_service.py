"""Source bias module: seed reference table + LLM-assessed bias cached in SQLite.

Public API (used by T5/T6/T7 consumers):
- SEED_BIAS: dict domain -> {bias, media_bias_factuality_rating, notes}.
- get_bias(domain) -> dict: cached bias_json, else SEED_BIAS, else placeholder.
- assess_bias(domain) -> dict: LLM assessment cached in sources.bias_json;
  falls back to SEED_BIAS or placeholder on LLMError/unparseable output.
- ensure_source(domain) -> None: insert domain into sources if missing.
- set_excluded(domain, excluded: bool) -> None: update sources.excluded.
- list_sources() -> list[dict]: domain, bias (dict), excluded (bool).
"""

import json

from app import llm_service
from app.db import get_connection

PLACEHOLDER = {"bias": "unknown", "notes": "No bias data available"}

# Ratings loosely follow Ad Fontes Media-style labels.
SEED_BIAS = {
    "reuters.com": {
        "bias": "center",
        "media_bias_factuality_rating": "high",
        "notes": "Wire service focused on straight news reporting.",
    },
    "apnews.com": {
        "bias": "center",
        "media_bias_factuality_rating": "high",
        "notes": "Nonprofit wire service; minimal editorializing.",
    },
    "bbc.com": {
        "bias": "center-left",
        "media_bias_factuality_rating": "high",
        "notes": "UK public broadcaster; generally factual with a mild left-of-center slant.",
    },
    "cnn.com": {
        "bias": "left",
        "media_bias_factuality_rating": "mixed",
        "notes": "Leans liberal in framing and commentary; opinion sections distinct from news.",
    },
    "foxnews.com": {
        "bias": "right",
        "media_bias_factuality_rating": "mixed",
        "notes": "Leans conservative, especially on prime-time commentary.",
    },
    "nytimes.com": {
        "bias": "left",
        "media_bias_factuality_rating": "high",
        "notes": "Liberal-leaning newsroom; reporting generally well-sourced.",
    },
    "wsj.com": {
        "bias": "right",
        "media_bias_factuality_rating": "high",
        "notes": "Business-focused; news pages centrist, editorials conservative.",
    },
    "theguardian.com": {
        "bias": "left",
        "media_bias_factuality_rating": "high",
        "notes": "Progressive outlook; strong investigative reporting.",
    },
    "npr.org": {
        "bias": "center-left",
        "media_bias_factuality_rating": "high",
        "notes": "US public radio; factual reporting with a mild left slant.",
    },
    "breitbart.com": {
        "bias": "right",
        "media_bias_factuality_rating": "low",
        "notes": "Far-right commentary; opinion-heavy with frequent factual disputes.",
    },
    "dailymail.co.uk": {
        "bias": "right",
        "media_bias_factuality_rating": "low",
        "notes": "UK tabloid; sensationalist with mixed factual reliability.",
    },
    "drudgereport.com": {
        "bias": "right",
        "media_bias_factuality_rating": "mixed",
        "notes": "Aggregator with conservative curation and headline framing.",
    },
    "huffpost.com": {
        "bias": "left",
        "media_bias_factuality_rating": "mixed",
        "notes": "Liberal-leaning mix of news and opinion.",
    },
    "nypost.com": {
        "bias": "right",
        "media_bias_factuality_rating": "mixed",
        "notes": "NY tabloid; conservative editorial stance.",
    },
    "economist.com": {
        "bias": "center",
        "media_bias_factuality_rating": "high",
        "notes": "Classically liberal on economics, socially moderate; strong analysis.",
    },
}

_BIAS_PROMPT = (
    "Assess the political bias and factuality of news outlet {domain}. "
    "Respond ONLY with a JSON object with exactly these keys: "
    '"bias" (one of: far-left, left, center-left, center, center-right, right, far-right), '
    '"media_bias_factuality_rating" (one of: high, mixed, low), '
    '"notes" (one or two sentences explaining the assessment).'
)


def _fallback(domain: str) -> dict:
    """SEED_BIAS entry for domain, or the unknown placeholder."""
    return dict(SEED_BIAS.get(domain, PLACEHOLDER))


def get_bias(domain: str) -> dict:
    """Cached bias_json if present and non-empty; else SEED_BIAS; else placeholder."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT bias_json FROM sources WHERE domain = ?", (domain,)
        ).fetchone()
    if row is not None:
        try:
            cached = json.loads(row["bias_json"])
        except (TypeError, ValueError):
            cached = None
        if isinstance(cached, dict) and cached:
            return cached
    return _fallback(domain)


def assess_bias(domain: str) -> dict:
    """LLM bias assessment cached in sources.bias_json; falls back on failure."""
    try:
        raw = llm_service.chat([{"role": "user", "content": _BIAS_PROMPT.format(domain=domain)}])
        parsed = json.loads(raw)
        if not isinstance(parsed, dict) or "bias" not in parsed:
            raise ValueError("missing 'bias' key")
    except (llm_service.LLMError, ValueError):
        return _fallback(domain)

    result = {
        "bias": parsed.get("bias", "unknown"),
        "media_bias_factuality_rating": parsed.get("media_bias_factuality_rating", "unknown"),
        "notes": parsed.get("notes", ""),
    }
    ensure_source(domain)
    with get_connection() as conn:
        conn.execute(
            "UPDATE sources SET bias_json = ? WHERE domain = ?",
            (json.dumps(result), domain),
        )
        conn.commit()
    return result


def ensure_source(domain: str) -> None:
    """Insert domain into sources (excluded=0) if not already present."""
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO sources (domain, excluded) VALUES (?, 0) "
            "ON CONFLICT(domain) DO NOTHING",
            (domain,),
        )
        conn.commit()


def set_excluded(domain: str, excluded: bool) -> None:
    """Set the excluded flag for a source."""
    with get_connection() as conn:
        conn.execute(
            "UPDATE sources SET excluded = ? WHERE domain = ?",
            (1 if excluded else 0, domain),
        )
        conn.commit()


def list_sources() -> list:
    """All sources as {domain, bias: dict, excluded: bool}."""
    with get_connection() as conn:
        rows = conn.execute("SELECT domain, bias_json, excluded FROM sources ORDER BY domain").fetchall()
    result = []
    for row in rows:
        try:
            bias = json.loads(row["bias_json"])
        except (TypeError, ValueError):
            bias = {}
        if not isinstance(bias, dict) or not bias:
            bias = _fallback(row["domain"])
        result.append({
            "domain": row["domain"],
            "bias": bias,
            "excluded": bool(row["excluded"]),
        })
    return result