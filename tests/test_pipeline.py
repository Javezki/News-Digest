"""Tests for the end-to-end digest pipeline and its API routes.

Mocks searxng_client.search_news, llm_service.dedupe_and_rank, and
agentic_loop.run_agentic_loop so no network/LLM traffic occurs.
"""

import json

import pytest
from fastapi.testclient import TestClient

from app import pipeline, prompts
from app.db import get_connection
from app.searxng_client import Article, SearXNGError


def _articles():
    return [
        Article(title="A", url="https://reuters.com/a", domain="reuters.com",
                content_snippet="snippet a"),
        Article(title="B", url="https://cnn.com/b", domain="cnn.com",
                content_snippet="snippet b"),
    ]


@pytest.fixture()
def prompt(db_path):
    return prompts.create_prompt("climate", "09:00")


@pytest.fixture()
def mocked(monkeypatch):
    from app import agentic_loop, llm_service, searxng_client

    monkeypatch.setattr(
        searxng_client, "search_news", lambda query, max_results=20: _articles()
    )
    monkeypatch.setattr(
        llm_service, "dedupe_and_rank", lambda articles, query, **kw: articles
    )
    monkeypatch.setattr(
        agentic_loop, "run_agentic_loop",
        lambda articles, topic, **kw: {
            "agreed_claims": [{
                "claim": "c1",
                "confidence": 0.9,
                "reasoning": "corroborated",
                "sources": [{
                    "domain": "reuters.com",
                    "url": "https://reuters.com/a",
                    "title": "A",
                    "bias": {"bias": "center", "media_bias_factuality_rating": "high", "notes": "n"},
                }],
            }],
            "summary": "Digest text",
            "rejected_claims": [{"claim": "c2", "reason": "unverified"}],
            # Deduped per-claim sources list from the loop drives persisted
            # top-level sources so UI [n] numbering matches claim citations.
            "sources": [{
                "domain": "reuters.com",
                "url": "https://reuters.com/a",
                "title": "A",
                "bias": {"bias": "center", "media_bias_factuality_rating": "high", "notes": "n"},
            }],
        },
    )


def _runs_rows(prompt_id):
    with get_connection() as conn:
        return conn.execute(
            "SELECT * FROM runs WHERE prompt_id = ?", (prompt_id,)
        ).fetchall()


def test_run_digest_happy_path(prompt, mocked):
    result = pipeline.run_digest(prompt.id)

    assert result["content"] == "Digest text"
    assert result["agreed_claims"][0]["claim"] == "c1"
    assert result["agreed_claims"][0]["sources"][0]["domain"] == "reuters.com"
    assert result["rejected_claims"] == [{"claim": "c2", "reason": "unverified"}]
    # Persisted/served sources are the deduped per-claim list from the loop,
    # so the UI's [n] citation numbering matches the claims it resolves.
    assert [s["domain"] for s in result["sources"]] == ["reuters.com"]
    assert result["sources"][0]["bias"]["bias"] == "center"
    assert result["sources"][0]["url"] == "https://reuters.com/a"

    # Summary row persisted with parsed claims and sources.
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM summaries WHERE id = ?", (result["summary_id"],)
        ).fetchone()
    assert row is not None
    assert row["prompt_id"] == prompt.id
    assert row["content"] == "Digest text"
    assert json.loads(row["agreed_claims_json"])[0]["claim"] == "c1"
    assert json.loads(row["sources_json"])[0]["domain"] == "reuters.com"

    # runs row recorded with status ok.
    runs = _runs_rows(prompt.id)
    assert len(runs) == 1
    assert runs[0]["status"] == "ok"


def test_run_digest_error_records_error_run(prompt, monkeypatch):
    from app import searxng_client

    def boom(query, max_results=20):
        raise SearXNGError("instance down")

    monkeypatch.setattr(searxng_client, "search_news", boom)

    with pytest.raises(SearXNGError):
        pipeline.run_digest(prompt.id)

    runs = _runs_rows(prompt.id)
    assert len(runs) == 1
    assert runs[0]["status"] == "error"
    assert "instance down" in runs[0]["log"]


def test_run_digest_missing_prompt_raises(db_path):
    with pytest.raises(KeyError):
        pipeline.run_digest(999)


def test_run_route_and_summary_routes(db_path, mocked):
    from app.main import create_app

    app = create_app()
    with TestClient(app) as client:
        p = prompts.create_prompt("climate", "09:00")

        resp = client.post(f"/api/prompts/{p.id}/run")
        assert resp.status_code == 200
        data = resp.json()
        assert data["content"] == "Digest text"
        assert data["summary_id"] >= 1

        resp = client.get(f"/api/prompts/{p.id}/summaries")
        assert resp.status_code == 200
        summaries = resp.json()
        assert len(summaries) == 1
        assert summaries[0]["content"] == "Digest text"

        resp = client.get(f"/api/summaries/{data['summary_id']}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["content"] == "Digest text"
        assert body["agreed_claims"][0]["claim"] == "c1"
        assert body["sources"][0]["domain"] == "reuters.com"
        assert body["sources"][0]["bias"]["bias"] == "center"


def test_run_route_404_for_missing_prompt(db_path, mocked):
    from app.main import create_app

    with TestClient(create_app()) as client:
        assert client.post("/api/prompts/999/run").status_code == 404
        assert client.get("/api/prompts/999/summaries").status_code == 404
        assert client.get("/api/summaries/999").status_code == 404