"""Source bias module: seed reference table + LLM-assessed bias cached in SQLite.

Public API (used by T5/T6/T7 consumers):
- SEED_BIAS: dict domain -> {bias, media_bias_factuality_rating, notes}.
- get_bias(domain) -> dict: cached bias_json, else SEED_BIAS, else placeholder.
- assess_bias(domain) -> dict: self-consistency LLM assessment cached in
  sources.bias_json. Calls llm_service.chat BIAS_SAMPLE_K times per assessment
  (default 3, env BIAS_SAMPLE_K), per-field majority-votes bias and
  media_bias_factuality_rating across parsed samples, and records additive
  keys bias_votes / media_bias_factuality_votes / bias_confidence (agreement,
  in [0,1]). Existing keys bias/media_bias_factuality_rating/notes/owner/
  funding carry modal-voted values. Unparseable samples are skipped; on LLM
  errors or zero parsed samples it falls back to SEED_BIAS or placeholder
  WITHOUT caching.
- ensure_assessed(domain) -> dict: get_bias result, running assess_bias only
  when the domain has no cached bias_json and is not in SEED_BIAS. The cached
  fast path costs zero LLM calls; an uncached unknown domain costs exactly
  BIAS_SAMPLE_K llm_service.chat calls (self-consistency sampling) until a
  successful assessment is cached.
- assess_article_author(title, url, domain) -> dict: {author, author_notes};
  per-article LLM assessment, NOT cached in sources.bias_json (author data is
  per-article, not per-outlet); never raises (LLM failure yields empty strings).
- ensure_source(domain) -> None: insert domain into sources if missing.
- set_excluded(domain, excluded: bool) -> None: update sources.excluded.
- list_sources() -> list[dict]: domain, bias (dict), excluded (bool).
"""

import json
import os
from collections import Counter

from app import llm_service
from app.db import get_connection

PLACEHOLDER = {"bias": "unknown", "notes": "No bias data available"}

# Self-consistency sampling: assess_bias makes this many llm_service.chat
# calls per assessment; override with env BIAS_SAMPLE_K (invalid/zero values
# fall back to the default).
BIAS_SAMPLE_K = 3

# Stable preference order for deterministic tie-breaking of modal votes:
# higher index wins ties, so all-distinct responses resolve to the highest-
# ranked recognized label (bias: left < center < right).
_BIAS_PREFERENCE_ORDER = [
    "far-left", "left", "center-left", "center", "center-right", "right", "far-right",
]
_FACTUALITY_PREFERENCE_ORDER = ["low", "mixed", "high"]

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
    '"notes" (one or two sentences explaining the assessment), '
    '"owner" (string naming who owns the outlet), '
    '"funding" (string describing the outlet\'s primary money source).'
)

_AUTHOR_PROMPT = (
    "Identify the author of the news article titled '{title}' at {url} on {domain}. "
    "If the author cannot be determined, use empty strings. "
    "Respond ONLY with a JSON object with exactly these keys: "
    '"author" (the author\'s name, or an empty string if unknown), '
    '"author_notes" (one or two sentences on the author\'s qualifications or '
    "credibility, or an empty string if unknown)."
)


def _fallback(domain: str) -> dict:
    """SEED_BIAS entry for domain, or the unknown placeholder."""
    return dict(SEED_BIAS.get(domain, PLACEHOLDER))


def _get_cached_bias(domain: str):
    """Parsed bias_json dict for domain, or None when absent/unparseable."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT bias_json FROM sources WHERE domain = ?", (domain,)
        ).fetchone()
    try:
        cached = json.loads(row["bias_json"]) if row is not None else None
    except (TypeError, ValueError):
        cached = None
    if isinstance(cached, dict) and cached:
        return cached
    return None


def _merge_bias_json(domain: str, result: dict) -> None:
    """Merge result into sources.bias_json, preserving unrelated cached keys."""
    ensure_source(domain)
    with get_connection() as conn:
        row = conn.execute(
            "SELECT bias_json FROM sources WHERE domain = ?", (domain,)
        ).fetchone()
    try:
        cached = json.loads(row["bias_json"]) if row is not None else None
    except (TypeError, ValueError):
        cached = None
    if not isinstance(cached, dict):
        cached = {}
    cached.update(result)
    with get_connection() as conn:
        conn.execute(
            "UPDATE sources SET bias_json = ? WHERE domain = ?",
            (json.dumps(cached), domain),
        )
        conn.commit()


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


def _sample_k() -> int:
    """Effective sample count: env BIAS_SAMPLE_K if it parses to >= 1, else BIAS_SAMPLE_K."""
    try:
        k = int(os.environ.get("BIAS_SAMPLE_K", ""))
    except ValueError:
        return BIAS_SAMPLE_K
    return k if k >= 1 else BIAS_SAMPLE_K


def _modal_vote(values, preference_order):
    """Deterministic modal vote: highest count wins; ties break by stable
    preference order (later index beats earlier), then first-seen order for
    unrecognized labels. Returns the winning value."""
    counts = Counter(values)
    if not counts:
        return None
    rank = {label: i for i, label in enumerate(preference_order)}
    return max(counts, key=lambda v: (counts[v], rank.get(v, -1)))


def _agreement(value, counts):
    """Fractional agreement of the modal value with all parsed samples, in [0,1]."""
    if not counts:
        return 0.0
    return counts[value] / sum(counts.values())


def assess_bias(domain: str) -> dict:
    """Self-consistency LLM assessment cached in sources.bias_json.

    Makes _sample_k() llm_service.chat calls per assessment; each response is
    parsed independently (unparseable samples are skipped), then per-field
    modal votes decide bias/media_bias_factuality_rating. Per-field vote
    distributions and agreement-based confidence are recorded as additive
    bias_json keys. On LLM errors or zero parsed samples the fallback is
    returned and NOT cached: a transient failure must not permanently pin a
    placeholder/seed value; a later run may retry.
    """
    k = _sample_k()
    messages = [{"role": "user", "content": _BIAS_PROMPT.format(domain=domain)}]
    samples = []
    for _ in range(k):
        try:
            raw = llm_service.chat(messages)
            parsed = json.loads(raw)
            if not isinstance(parsed, dict) or "bias" not in parsed:
                raise ValueError("missing 'bias' key")
            samples.append(parsed)
        except (llm_service.LLMError, ValueError):
            continue  # partial parse failures aggregate over parsed samples
    if not samples:
        return _fallback(domain)

    bias_values = [s["bias"] for s in samples]
    factuality_values = [s.get("media_bias_factuality_rating", "unknown") for s in samples]
    bias_votes = dict(Counter(bias_values))
    factuality_votes = dict(Counter(factuality_values))
    bias = _modal_vote(bias_values, _BIAS_PREFERENCE_ORDER)
    factuality = _modal_vote(factuality_values, _FACTUALITY_PREFERENCE_ORDER)
    confidence = (_agreement(bias, bias_votes) + _agreement(factuality, factuality_votes)) / 2.0

    result = {
        "bias": bias,
        "media_bias_factuality_rating": factuality,
        # Additive keys: vote distributions and agreement confidence.
        "bias_votes": bias_votes,
        "media_bias_factuality_votes": factuality_votes,
        "bias_confidence": confidence,
        "notes": next((s.get("notes", "") for s in reversed(samples) if s.get("notes")), ""),
        "owner": next((s.get("owner", "") for s in reversed(samples) if "owner" in s), ""),
        "funding": next((s.get("funding", "") for s in reversed(samples) if "funding" in s), ""),
    }

    # Read-modify-write: preserve unrelated cached keys instead of clobbering
    # bias_json wholesale.
    _merge_bias_json(domain, result)
    return result


def ensure_assessed(domain: str) -> dict:
    """Return the domain's bias assessment, using the LLM only when needed.

    Skips the LLM call when sources.bias_json is already non-empty or the
    domain is in SEED_BIAS; otherwise runs assess_bias (which caches a
    successful result). Failed assessments are not cached, so they may be
    retried on the next run.
    """
    if _get_cached_bias(domain) is not None:
        return get_bias(domain)
    if domain in SEED_BIAS:
        return get_bias(domain)
    return assess_bias(domain)


def assess_article_author(title: str, url: str, domain: str) -> dict:
    """Per-article LLM author assessment; never raises.

    Returns {"author": str, "author_notes": str}. Author data is per-article
    (different articles from the same outlet have different authors), so it
    is NOT cached in sources.bias_json; callers pass the result into the
    digest loop directly. On LLMError/unparseable output the values degrade
    to empty strings.
    """
    try:
        raw = llm_service.chat([{"role": "user", "content": _AUTHOR_PROMPT.format(
            title=title, url=url, domain=domain)}])
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise ValueError("author response is not a JSON object")
        author = parsed.get("author", "")
        author_notes = parsed.get("author_notes", "")
    except (llm_service.LLMError, ValueError):
        author = ""
        author_notes = ""
    return {"author": author, "author_notes": author_notes}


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