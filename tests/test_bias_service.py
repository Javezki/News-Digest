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
    """Uncached, non-seed outlet gets exactly one LLM assessment, cached for next time."""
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

    # Second call hits the cache: no additional LLM traffic.
    result2 = bias_service.ensure_assessed("fresh-outlet.example")
    assert result2["bias"] == "right"
    assert len(calls) == 1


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
    # Failure is not cached: a subsequent run retries the assessment.
    bias_service.ensure_assessed("nowhere.example")
    assert len(calls) == 2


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