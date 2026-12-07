"""Tests for app.bias_service: seed table, cache, LLM assessment, exclusion."""

import json

import pytest

from app import bias_service, db, llm_service


# --- SEED_BIAS ---


def test_seed_bias_has_required_outlets_and_shape():
    required = {
        "reuters.com", "apnews.com", "bbc.com", "cnn.com", "foxnews.com",
        "nytimes.com", "wsj.com", "theguardian.com", "npr.org", "breitbart.com",
        "dailymail.co.uk", "drudgereport.com", "huffpost.com", "nypost.com",
        "economist.com",
    }
    assert required.issubset(bias_service.SEED_BIAS.keys())
    assert len(bias_service.SEED_BIAS) >= 15
    for entry in bias_service.SEED_BIAS.values():
        assert set(entry.keys()) == {"bias", "media_bias_factuality_rating", "notes"}
        assert isinstance(entry["bias"], str) and entry["bias"]


# --- get_bias ---


def test_get_bias_seed_lookup(db_path):
    result = bias_service.get_bias("reuters.com")
    assert result["bias"] == bias_service.SEED_BIAS["reuters.com"]["bias"]


def test_get_bias_cache_hit_overrides_seed(db_path):
    bias_service.ensure_source("reuters.com")
    cached = {"bias": "custom-cached", "media_bias_factuality_rating": "x", "notes": "n"}
    with db.get_connection() as conn:
        conn.execute(
            "UPDATE sources SET bias_json = ? WHERE domain = ?",
            (json.dumps(cached), "reuters.com"),
        )
        conn.commit()
    assert bias_service.get_bias("reuters.com") == cached


def test_get_bias_placeholder_for_unknown_domain(db_path):
    result = bias_service.get_bias("nowhere.example")
    assert result == {"bias": "unknown", "notes": "No bias data available"}


def test_get_bias_falls_through_empty_bias_json(db_path):
    bias_service.ensure_source("reuters.com")  # bias_json defaults to '{}'
    assert bias_service.get_bias("reuters.com")["bias"] == bias_service.SEED_BIAS["reuters.com"]["bias"]


# --- assess_bias ---


def test_assess_bias_llm_success_caches_result(db_path, monkeypatch):
    llm_response = json.dumps({
        "bias": "center-right",
        "media_bias_factuality_rating": "mostly-factual",
        "notes": "Slightly conservative commentary.",
    })
    monkeypatch.setattr(llm_service, "chat", lambda messages, temperature=0.3: llm_response)

    result = bias_service.assess_bias("example-news.com")
    assert result["bias"] == "center-right"
    assert result["media_bias_factuality_rating"] == "mostly-factual"

    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT bias_json FROM sources WHERE domain = ?", ("example-news.com",)
        ).fetchone()
    assert json.loads(row["bias_json"])["bias"] == "center-right"


def test_assess_bias_llm_error_falls_back_to_seed(db_path, monkeypatch):
    def boom(messages, temperature=0.3):
        raise llm_service.LLMError("down")

    monkeypatch.setattr(llm_service, "chat", boom)
    result = bias_service.assess_bias("cnn.com")
    assert result["bias"] == bias_service.SEED_BIAS["cnn.com"]["bias"]


def test_assess_bias_llm_error_falls_back_to_placeholder(db_path, monkeypatch):
    def boom(messages, temperature=0.3):
        raise llm_service.LLMError("down")

    monkeypatch.setattr(llm_service, "chat", boom)
    result = bias_service.assess_bias("nowhere.example")
    assert result == {"bias": "unknown", "notes": "No bias data available"}


def test_assess_bias_unparseable_response_falls_back(db_path, monkeypatch):
    monkeypatch.setattr(llm_service, "chat", lambda messages, temperature=0.3: "not json at all")
    result = bias_service.assess_bias("cnn.com")
    assert result["bias"] == bias_service.SEED_BIAS["cnn.com"]["bias"]


def test_assess_bias_parses_owner_and_funding(db_path, monkeypatch):
    llm_response = json.dumps({
        "bias": "center",
        "media_bias_factuality_rating": "high",
        "notes": "Wire service.",
        "owner": "Thomson Reuters",
        "funding": "public markets",
    })
    monkeypatch.setattr(llm_service, "chat", lambda messages, temperature=0.3: llm_response)

    result = bias_service.assess_bias("example-news.com")
    assert result["owner"] == "Thomson Reuters"
    assert result["funding"] == "public markets"

    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT bias_json FROM sources WHERE domain = ?", ("example-news.com",)
        ).fetchone()
    cached = json.loads(row["bias_json"])
    assert cached["owner"] == "Thomson Reuters"
    assert cached["funding"] == "public markets"


def test_assess_bias_missing_owner_funding_degrade_to_empty_strings(db_path, monkeypatch):
    llm_response = json.dumps({
        "bias": "left",
        "media_bias_factuality_rating": "high",
        "notes": "Old-shape response without owner/funding.",
    })
    monkeypatch.setattr(llm_service, "chat", lambda messages, temperature=0.3: llm_response)

    result = bias_service.assess_bias("example-news.com")
    assert result["owner"] == ""
    assert result["funding"] == ""
    assert result["bias"] == "left"


def test_assess_bias_preserves_cached_author_keys(db_path, monkeypatch):
    """assess_bias must not clobber author/author_notes cached by assess_article_author."""
    bias_service.ensure_source("example-news.com")
    existing = {
        "bias": "center",
        "media_bias_factuality_rating": "high",
        "notes": "old notes",
        "author": "Jane Doe",
        "author_notes": "Veteran correspondent.",
    }
    with db.get_connection() as conn:
        conn.execute(
            "UPDATE sources SET bias_json = ? WHERE domain = ?",
            (json.dumps(existing), "example-news.com"),
        )
        conn.commit()

    llm_response = json.dumps({
        "bias": "center-left",
        "media_bias_factuality_rating": "mixed",
        "notes": "Fresh assessment.",
        "owner": "Some Owner",
        "funding": "advertising",
    })
    monkeypatch.setattr(llm_service, "chat", lambda messages, temperature=0.3: llm_response)

    result = bias_service.assess_bias("example-news.com")
    assert result["bias"] == "center-left"
    assert result["owner"] == "Some Owner"

    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT bias_json FROM sources WHERE domain = ?", ("example-news.com",)
        ).fetchone()
    cached = json.loads(row["bias_json"])
    # New bias keys updated, author keys preserved.
    assert cached["bias"] == "center-left"
    assert cached["notes"] == "Fresh assessment."
    assert cached["author"] == "Jane Doe"
    assert cached["author_notes"] == "Veteran correspondent."


# --- ensure_assessed ---


def _cache_bias_json(domain, cached):
    bias_service.ensure_source(domain)
    with db.get_connection() as conn:
        conn.execute(
            "UPDATE sources SET bias_json = ? WHERE domain = ?",
            (json.dumps(cached), domain),
        )
        conn.commit()


def test_ensure_assessed_calls_llm_and_caches_for_uncached_domain(db_path, monkeypatch):
    """Uncached, non-seed outlet gets exactly k LLM samples, cached for next time."""
    calls = []
    llm_response = json.dumps({
        "bias": "right", "media_bias_factuality_rating": "mixed", "notes": "n",
    })

    def chat(messages, temperature=0.3):
        calls.append(messages)
        return llm_response

    monkeypatch.setattr(llm_service, "chat", chat)

    result = bias_service.ensure_assessed("fresh-outlet.example")
    assert result["bias"] == "right"

    # First assessment costs exactly k samples...
    assert len(calls) == bias_service.BIAS_SAMPLE_K

    # Second call hits the cache: no additional LLM traffic.
    result2 = bias_service.ensure_assessed("fresh-outlet.example")
    assert result2["bias"] == "right"
    assert len(calls) == bias_service.BIAS_SAMPLE_K


def test_ensure_assessed_skips_llm_for_seed_domain(db_path, monkeypatch):
    """SEED_BIAS outlets never trigger an LLM call."""
    def boom(messages, temperature=0.3):
        raise AssertionError("ensure_assessed must not call the LLM for seeded domains")

    monkeypatch.setattr(llm_service, "chat", boom)
    result = bias_service.ensure_assessed("reuters.com")
    assert result == bias_service.SEED_BIAS["reuters.com"]


def test_ensure_assessed_skips_llm_when_bias_json_cached(db_path, monkeypatch):
    """A non-empty cached bias_json short-circuits even for non-seed outlets."""
    _cache_bias_json("cached-outlet.example", {"bias": "center", "notes": "cached"})

    def boom(messages, temperature=0.3):
        raise AssertionError("ensure_assessed must not call the LLM when bias is cached")

    monkeypatch.setattr(llm_service, "chat", boom)
    result = bias_service.ensure_assessed("cached-outlet.example")
    assert result["bias"] == "center"


def test_ensure_assessed_llm_failure_returns_placeholder_and_allows_retry(db_path, monkeypatch):
    """LLM failure on an uncached domain returns the placeholder WITHOUT
    caching it, so a later run may retry (no permanently pinned placeholder)."""
    calls = []

    def boom(messages, temperature=0.3):
        calls.append(messages)
        raise llm_service.LLMError("down")

    monkeypatch.setattr(llm_service, "chat", boom)

    result = bias_service.ensure_assessed("nowhere.example")
    assert result == {"bias": "unknown", "notes": "No bias data available"}
    # Failure is not cached: a subsequent run retries the assessment (k samples per run).
    bias_service.ensure_assessed("nowhere.example")
    assert len(calls) == 2 * bias_service.BIAS_SAMPLE_K


def test_ensure_assessed_assesses_seed_domain_with_empty_cache(db_path, monkeypatch):
    """SEED_BIAS + empty bias_json: seed data is authoritative; no LLM call."""
    bias_service.ensure_source("cnn.com")  # bias_json defaults to '{}'
    monkeypatch.setattr(llm_service, "chat", lambda messages, temperature=0.3: (_ for _ in ()).throw(
        AssertionError("no LLM call expected")))
    result = bias_service.ensure_assessed("cnn.com")
    assert result["bias"] == bias_service.SEED_BIAS["cnn.com"]["bias"]


# --- assess_article_author ---


def test_assess_article_author_success_does_not_touch_bias_json(db_path, monkeypatch):
    """Author data is per-article: cached bias_json must stay untouched."""
    _cache_bias_json("example-news.com", {"bias": "center", "notes": "n"})
    llm_response = json.dumps({"author": "Jane Doe", "author_notes": "Veteran correspondent."})
    monkeypatch.setattr(llm_service, "chat", lambda messages, temperature=0.3: llm_response)

    result = bias_service.assess_article_author(
        "Some story", "https://example-news.com/story", "example-news.com"
    )
    assert result == {"author": "Jane Doe", "author_notes": "Veteran correspondent."}

    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT bias_json FROM sources WHERE domain = ?", ("example-news.com",)
        ).fetchone()
    cached = json.loads(row["bias_json"])
    # No author keys written into the per-domain cache.
    assert cached == {"bias": "center", "notes": "n"}


def test_assess_article_author_unknown_domain_writes_nothing(db_path, monkeypatch):
    """Per-article semantics: no sources row or bias_json is created as a side effect."""
    llm_response = json.dumps({"author": "", "author_notes": ""})
    monkeypatch.setattr(llm_service, "chat", lambda messages, temperature=0.3: llm_response)

    result = bias_service.assess_article_author(
        "Story", "https://fresh.example/article", "fresh.example"
    )
    assert result == {"author": "", "author_notes": ""}
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT bias_json FROM sources WHERE domain = ?", ("fresh.example",)
        ).fetchone()
    assert row is None


def test_assess_article_author_llm_error_yields_empty_strings_without_raising(db_path, monkeypatch):
    def boom(messages, temperature=0.3):
        raise llm_service.LLMError("down")

    monkeypatch.setattr(llm_service, "chat", boom)
    result = bias_service.assess_article_author(
        "Story", "https://example-news.com/story", "example-news.com"
    )
    assert result == {"author": "", "author_notes": ""}


def test_assess_article_author_unparseable_response_yields_empty_strings(db_path, monkeypatch):
    monkeypatch.setattr(llm_service, "chat", lambda messages, temperature=0.3: "nope")
    result = bias_service.assess_article_author(
        "Story", "https://example-news.com/story", "example-news.com"
    )
    assert result == {"author": "", "author_notes": ""}


# --- ensure_source / set_excluded / list_sources ---


def test_ensure_source_inserts_once(db_path):
    bias_service.ensure_source("example.com")
    bias_service.ensure_source("example.com")  # idempotent, no unique violation
    with db.get_connection() as conn:
        rows = conn.execute("SELECT domain, excluded FROM sources WHERE domain = ?", ("example.com",)).fetchall()
    assert len(rows) == 1
    assert rows[0]["excluded"] == 0


def test_set_excluded_toggles_flag(db_path):
    bias_service.ensure_source("example.com")
    bias_service.set_excluded("example.com", True)
    with db.get_connection() as conn:
        row = conn.execute("SELECT excluded FROM sources WHERE domain = ?", ("example.com",)).fetchone()
    assert row["excluded"] == 1
    bias_service.set_excluded("example.com", False)
    with db.get_connection() as conn:
        row = conn.execute("SELECT excluded FROM sources WHERE domain = ?", ("example.com",)).fetchone()
    assert row["excluded"] == 0


def test_list_sources_returns_domain_bias_and_excluded(db_path):
    bias_service.ensure_source("cnn.com")
    bias_service.set_excluded("cnn.com", True)
    bias_service.ensure_source("reuters.com")
    sources = bias_service.list_sources()
    by_domain = {s["domain"]: s for s in sources}
    assert set(by_domain) == {"cnn.com", "reuters.com"}
    assert by_domain["cnn.com"]["excluded"] is True
    assert by_domain["cnn.com"]["bias"]["bias"] == bias_service.SEED_BIAS["cnn.com"]["bias"]
    assert by_domain["reuters.com"]["excluded"] is False


# --- self-consistency sampling (bias-self-consistency task) ---


def _sample_chat(responses):
    """Build a chat stub returning the given responses per call, counting calls."""
    calls = []

    def chat(messages, temperature=0.3):
        calls.append(messages)
        return responses[min(len(calls) - 1, len(responses) - 1)]

    return chat, calls


def test_sample_k_env_override(monkeypatch):
    monkeypatch.setenv("BIAS_SAMPLE_K", "5")
    assert bias_service._sample_k() == 5


def test_sample_k_invalid_env_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("BIAS_SAMPLE_K", "not-a-number")
    assert bias_service._sample_k() >= 1


def test_sample_k_zero_env_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("BIAS_SAMPLE_K", "0")
    assert bias_service._sample_k() == bias_service.BIAS_SAMPLE_K


def test_assess_bias_makes_exactly_k_chat_calls(db_path, monkeypatch):
    """Each uncached assessment costs exactly k samples (default 3)."""
    monkeypatch.setattr(bias_service, "BIAS_SAMPLE_K", 4)
    responses = [
        json.dumps({"bias": "center", "media_bias_factuality_rating": "high", "notes": "n"}),
    ]
    chat, calls = _sample_chat(responses)
    monkeypatch.setattr(llm_service, "chat", chat)

    bias_service.assess_bias("vote-count.example")
    assert len(calls) == 4


def test_assess_bias_modal_vote_across_samples(db_path, monkeypatch):
    """bias/media_bias_factuality_rating carry the per-field modal values."""
    responses = [
        json.dumps({"bias": "center", "media_bias_factuality_rating": "high", "notes": "n1", "owner": "O1"}),
        json.dumps({"bias": "center", "media_bias_factuality_rating": "mixed", "notes": "n2", "owner": "O2"}),
        json.dumps({"bias": "right", "media_bias_factuality_rating": "high", "notes": "n3", "owner": ""}),
    ]
    chat, _ = _sample_chat(responses)
    monkeypatch.setattr(llm_service, "chat", chat)
    monkeypatch.setattr(bias_service, "BIAS_SAMPLE_K", 3)

    result = bias_service.assess_bias("vote.example")
    # 2/3 center beats 1/3 right; high (2) beats mixed (1) for factuality.
    assert result["bias"] == "center"
    assert result["media_bias_factuality_rating"] == "high"


def test_assess_bias_vote_tie_breaks_by_preference_order(db_path, monkeypatch):
    """1 vs 1 tie: bias preference order left < center < right decides."""
    responses = [
        json.dumps({"bias": "left", "media_bias_factuality_rating": "high"}),
        json.dumps({"bias": "right", "media_bias_factuality_rating": "high"}),
        json.dumps({"bias": "center", "media_bias_factuality_rating": "high"}),
    ]
    chat, _ = _sample_chat(responses)
    monkeypatch.setattr(llm_service, "chat", chat)
    monkeypatch.setattr(bias_service, "BIAS_SAMPLE_K", 3)

    # All three distinct: every count is 1 -> deterministic stable preference
    # order wins (right ranks above center and left).
    result = bias_service.assess_bias("tie.example")
    assert result["bias"] == "right"


def test_assess_bias_records_vote_distributions_and_confidence(db_path, monkeypatch):
    """Additive keys: per-field vote counts + agreement confidence in [0,1]."""
    responses = [
        json.dumps({"bias": "center", "media_bias_factuality_rating": "high", "notes": "n"}),
        json.dumps({"bias": "center", "media_bias_factuality_rating": "high", "notes": "n"}),
        json.dumps({"bias": "center", "media_bias_factuality_rating": "mixed", "notes": "n"}),
    ]
    chat, _ = _sample_chat(responses)
    monkeypatch.setattr(llm_service, "chat", chat)
    monkeypatch.setattr(bias_service, "BIAS_SAMPLE_K", 3)

    result = bias_service.assess_bias("dist.example")
    assert result["bias_votes"] == {"center": 3}
    assert result["media_bias_factuality_votes"] == {"high": 2, "mixed": 1}
    # Agreement = (3/3 + 2/3) / 2 ~= 0.833
    assert 0.0 <= result["bias_confidence"] <= 1.0
    assert abs(result["bias_confidence"] - ((3 / 3) + (2 / 3)) / 2) < 1e-9

    # Additive keys are persisted in bias_json alongside existing keys.
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT bias_json FROM sources WHERE domain = ?", ("dist.example",)
        ).fetchone()
    cached = json.loads(row["bias_json"])
    assert cached["bias"] == "center"
    assert cached["bias_votes"] == {"center": 3}
    assert cached["media_bias_factuality_votes"] == {"high": 2, "mixed": 1}
    assert 0.0 <= cached["bias_confidence"] <= 1.0


def test_assess_bias_partial_parse_failure_aggregates_parsed_samples(db_path, monkeypatch):
    """Unparseable samples are skipped; parsed samples still vote and cache."""
    responses = [
        json.dumps({"bias": "left", "media_bias_factuality_rating": "low", "notes": "n1"}),
        "totally not json",
        json.dumps({"bias": "left", "media_bias_factuality_rating": "low", "notes": "n2"}),
    ]
    chat, calls = _sample_chat(responses)
    monkeypatch.setattr(llm_service, "chat", chat)
    monkeypatch.setattr(bias_service, "BIAS_SAMPLE_K", 3)

    result = bias_service.assess_bias("partial.example")
    assert len(calls) == 3
    assert result["bias"] == "left"
    assert result["bias_votes"] == {"left": 2}
    assert result["bias_confidence"] == 1.0


def test_assess_bias_zero_parsed_samples_falls_back_without_caching(db_path, monkeypatch):
    """Every sample unparseable: fallback returned, nothing written to bias_json."""
    chat, calls = _sample_chat(["garbage one", "garbage two", "garbage three"])
    monkeypatch.setattr(llm_service, "chat", chat)
    monkeypatch.setattr(bias_service, "BIAS_SAMPLE_K", 3)

    result = bias_service.assess_bias("allgarbage.example")
    assert len(calls) == 3
    assert result == {"bias": "unknown", "notes": "No bias data available"}
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT bias_json FROM sources WHERE domain = ?", ("allgarbage.example",)
        ).fetchone()
    assert row is None  # failure not cached


def test_assess_bias_llm_error_still_falls_back_after_all_samples(db_path, monkeypatch):
    def boom(messages, temperature=0.3):
        raise llm_service.LLMError("down")

    monkeypatch.setattr(llm_service, "chat", boom)
    result = bias_service.assess_bias("cnn.com")
    assert result["bias"] == bias_service.SEED_BIAS["cnn.com"]["bias"]