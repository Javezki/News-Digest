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