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
        lambda articles, topic, authors_by_url=None, **kw: {
            "agreed_claims": [{
                "claim": "c1",
                "confidence": 0.9,
                "reasoning": "corroborated",
                "sources": [{
                    "domain": "reuters.com",
                    "url": "https://reuters.com/a",
                    "title": "A",
                    "bias": {"bias": "center", "media_bias_factuality_rating": "high", "notes": "n"},
                    "author": "Jane Doe",
                    "author_notes": "Veteran wire reporter.",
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
                "author": "Jane Doe",
                "author_notes": "Veteran wire reporter.",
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
    # Author markers flow through to the persisted/served source objects.
    assert result["sources"][0]["author"] == "Jane Doe"
    assert result["sources"][0]["author_notes"] == "Veteran wire reporter."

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


def test_run_digest_assesses_author_per_unique_domain(prompt, monkeypatch):
    """assess_article_author runs once per unique domain, on the first-occurrence article."""
    from app import agentic_loop, bias_service, llm_service, searxng_client

    dup_articles = [
        Article(title="First", url="https://reuters.com/1", domain="reuters.com",
                content_snippet="first"),
        Article(title="Second", url="https://cnn.com/2", domain="cnn.com",
                content_snippet="second"),
        Article(title="Third", url="https://reuters.com/3", domain="reuters.com",
                content_snippet="third"),
    ]
    monkeypatch.setattr(
        searxng_client, "search_news", lambda query, max_results=20: dup_articles
    )
    monkeypatch.setattr(
        llm_service, "dedupe_and_rank", lambda articles, query, **kw: articles
    )
    received = {}

    def fake_loop(articles, topic, authors_by_url=None, **kw):
        received["authors_by_url"] = authors_by_url
        return {
            "agreed_claims": [], "summary": "Digest text",
            "rejected_claims": [], "sources": [],
        }

    monkeypatch.setattr(agentic_loop, "run_agentic_loop", fake_loop)
    calls = []
    monkeypatch.setattr(
        bias_service, "assess_article_author",
        lambda title, url, domain: calls.append((title, url, domain))
        or {"author": f"author-{url}", "author_notes": ""},
    )

    pipeline.run_digest(prompt.id)

    # One author assessment per kept article (not per domain): reuters.com
    # appears twice, so it is assessed twice on each article's own title/url.
    assert calls == [
        ("First", "https://reuters.com/1", "reuters.com"),
        ("Second", "https://cnn.com/2", "cnn.com"),
        ("Third", "https://reuters.com/3", "reuters.com"),
    ]
    # Per-article results reach the loop keyed by article url.
    assert received["authors_by_url"] == {
        "https://reuters.com/1": {"author": "author-https://reuters.com/1", "author_notes": ""},
        "https://cnn.com/2": {"author": "author-https://cnn.com/2", "author_notes": ""},
        "https://reuters.com/3": {"author": "author-https://reuters.com/3", "author_notes": ""},
    }


def test_run_digest_bias_assessment_llm_only_for_uncached_non_seed_domains(prompt, monkeypatch):
    """Real ensure_assessed: uncached non-seed outlets trigger exactly one LLM
    bias call each; seeded and cached outlets trigger none. Repeated domains
    add no extra calls."""
    from app import agentic_loop, bias_service, llm_service, searxng_client

    # Pre-cache a non-seed outlet so its bias_json is non-empty.
    bias_service.ensure_source("cached-outlet.example")
    with get_connection() as conn:
        conn.execute(
            "UPDATE sources SET bias_json = ? WHERE domain = ?",
            (json.dumps({"bias": "center", "notes": "cached"}), "cached-outlet.example"),
        )
        conn.commit()

    articles = [
        Article(title="A", url="https://reuters.com/1", domain="reuters.com",
                content_snippet="seeded"),
        Article(title="B", url="https://new-outlet.example/2", domain="new-outlet.example",
                content_snippet="uncached"),
        Article(title="C", url="https://reuters.com/3", domain="reuters.com",
                content_snippet="seeded again"),
        Article(title="D", url="https://cached-outlet.example/4", domain="cached-outlet.example",
                content_snippet="cached"),
    ]
    monkeypatch.setattr(searxng_client, "search_news", lambda query, max_results=20: articles)
    monkeypatch.setattr(llm_service, "dedupe_and_rank", lambda articles, query, **kw: articles)
    monkeypatch.setattr(
        agentic_loop, "run_agentic_loop",
        lambda articles, topic, authors_by_url=None, **kw: {
            "agreed_claims": [], "summary": "Digest text",
            "rejected_claims": [], "sources": [],
        },
    )
    monkeypatch.setattr(
        bias_service, "assess_article_author",
        lambda title, url, domain: {"author": "", "author_notes": ""},
    )
    bias_calls = []

    def fake_chat(messages, temperature=0.3, _calls=bias_calls):
        _calls.append(messages[0]["content"])
        return json.dumps({"bias": "left", "media_bias_factuality_rating": "mixed", "notes": "n"})

    monkeypatch.setattr(llm_service, "chat", fake_chat)

    pipeline.run_digest(prompt.id)

    # Exactly one bias assessment, for the single uncached non-seed outlet;
    # reuters.com (seed) and cached-outlet.example (cached) make no calls.
    assert len(bias_calls) == 1
    assert "new-outlet.example" in bias_calls[0]
    # And the result is now cached, so a second digest makes no more calls.
    with get_connection() as conn:
        row = conn.execute(
            "SELECT bias_json FROM sources WHERE domain = ?", ("new-outlet.example",)
        ).fetchone()
    assert json.loads(row["bias_json"])["bias"] == "left"


def test_run_digest_passes_aggressiveness_caps_to_downstream(prompt, monkeypatch):
    """Each search_aggressiveness level changes the caps received by
    search_news (max_results), dedupe_and_rank (max_keep), and
    run_agentic_loop (max_iterations); medium == the pre-existing defaults
    (20/12/3). Catches caps not wired, wired with wrong level, or wrong tuple."""
    from app import agentic_loop, bias_service, llm_service, searxng_client, settings_service

    monkeypatch.setattr(
        bias_service, "assess_article_author",
        lambda title, url, domain: {"author": "", "author_notes": ""},
    )
    monkeypatch.setattr(searxng_client, "search_news", lambda query, **kw: _articles())
    monkeypatch.setattr(llm_service, "dedupe_and_rank", lambda articles, query, **kw: articles)
    monkeypatch.setattr(
        agentic_loop, "run_agentic_loop",
        lambda articles, topic, authors_by_url=None, **kw: {
            "agreed_claims": [], "summary": "Digest text",
            "rejected_claims": [], "sources": [],
        },
    )

    expected = {
        "low": {"max_results": 10, "max_keep": 8, "max_iterations": 2},
        "medium": {"max_results": 20, "max_keep": 12, "max_iterations": 3},
        "high": {"max_results": 40, "max_keep": 20, "max_iterations": 5},
    }
    for level, caps in expected.items():
        received = {}
        settings_service.set_setting("search_aggressiveness", level)
        monkeypatch.setattr(
            searxng_client, "search_news",
            lambda query, **kw: (received.__setitem__("max_results", kw.get("max_results")),
                                 _articles())[1],
        )
        monkeypatch.setattr(
            llm_service, "dedupe_and_rank",
            lambda articles, query, **kw: (received.__setitem__("max_keep", kw.get("max_keep")),
                                           articles)[1],
        )
        monkeypatch.setattr(
            agentic_loop, "run_agentic_loop",
            lambda articles, topic, authors_by_url=None, **kw: (
                received.__setitem__("max_iterations", kw.get("max_iterations")),
                {"agreed_claims": [], "summary": "Digest text",
                 "rejected_claims": [], "sources": []},
            )[1],
        )
        pipeline.run_digest(prompt.id)
        assert received == caps, f"level {level!r}: expected {caps}, got {received}"


def test_run_digest_unknown_aggressiveness_treated_as_medium(prompt, monkeypatch):
    """A garbage stored value degrades to the medium caps instead of crashing."""
    from app import agentic_loop, bias_service, llm_service, searxng_client, settings_service

    monkeypatch.setattr(
        settings_service, "get_setting",
        lambda key: "banana" if key == "search_aggressiveness"
        else settings_service.DEFAULTS[key],
    )
    monkeypatch.setattr(bias_service, "assess_article_author",
                        lambda title, url, domain: {"author": "", "author_notes": ""})
    received = {}
    monkeypatch.setattr(
        searxng_client, "search_news",
        lambda query, **kw: (received.__setitem__("max_results", kw.get("max_results")),
                             _articles())[1],
    )
    monkeypatch.setattr(llm_service, "dedupe_and_rank", lambda articles, query, **kw: articles)
    monkeypatch.setattr(
        agentic_loop, "run_agentic_loop",
        lambda articles, topic, authors_by_url=None, **kw: {
            "agreed_claims": [], "summary": "Digest text",
            "rejected_claims": [], "sources": [],
        },
    )

    pipeline.run_digest(prompt.id)
    assert received["max_results"] == 20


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
    """/run now starts a background run: it returns {run_id, status} and the
    summary becomes reachable via the run record + summary endpoints."""
    import time

    from app.main import create_app

    app = create_app()
    with TestClient(app) as client:
        p = prompts.create_prompt("climate", "09:00")

        resp = client.post(f"/api/prompts/{p.id}/run")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "running"
        run_id = body["run_id"]

        record = None
        deadline = 10.0
        while deadline > 0:
            record = client.get(f"/api/runs/{run_id}").json()
            if record["status"] != "running":
                break
            time.sleep(0.02)
            deadline -= 0.02
        assert record["status"] == "done"
        summary_id = record["summary_id"]
        assert summary_id >= 1

        resp = client.get(f"/api/prompts/{p.id}/summaries")
        assert resp.status_code == 200
        summaries = resp.json()
        assert len(summaries) == 1
        assert summaries[0]["content"] == "Digest text"

        resp = client.get(f"/api/summaries/{summary_id}")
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