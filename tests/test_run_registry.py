"""Tests for the in-memory run registry and pipeline progress callbacks.

Covers: background thread completes and records done + summary_id; error
path records status=error + message; events carry seq/stage/message/ts in
emission order and stay bounded (<=200 kept); the optional progress
callback keeps pipeline's return value/error policy unchanged.
"""

import threading

import pytest
from fastapi.testclient import TestClient

from app import pipeline, prompts, run_registry
from app.searxng_client import Article, SearXNGError


def _articles(n):
    return [
        Article(title=f"T{i}", url=f"https://reuters.com/{i}", domain="reuters.com",
                content_snippet=f"snippet {i}")
        for i in range(n)
    ]


@pytest.fixture()
def prompt(db_path):
    return prompts.create_prompt("climate", "09:00")


@pytest.fixture()
def mocked(monkeypatch):
    """Same happy-path mocking convention as test_pipeline.py."""
    from app import agentic_loop, bias_service, llm_service, searxng_client

    monkeypatch.setattr(searxng_client, "search_news", lambda query, max_results=20: _articles(2))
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


def _wait_for(run_id, timeout=10.0):
    """Poll until the run leaves 'running' or the timeout expires."""
    deadline = timeout
    import time

    while deadline > 0:
        record = run_registry.get_run(run_id)
        if record is not None and record["status"] != "running":
            return record
        time.sleep(0.02)
        deadline -= 0.02
    raise AssertionError(f"run {run_id} did not finish within {timeout}s")


# --- registry: success path ----------------------------------------------


def test_start_run_completes_with_done_and_summary_id(prompt, mocked):
    """Failure caught: background thread never flips status or drops the
    summary_id, which would leave the polling UI stuck on 'running'."""
    run_id = run_registry.start_run(prompt.id)
    record = _wait_for(run_id)

    assert record["id"] == run_id
    assert record["prompt_id"] == prompt.id
    assert record["status"] == "done"
    assert record["summary_id"] is not None
    assert record.get("error") is None
    stages = [e["stage"] for e in record["events"]]
    assert "done" in stages


def test_registry_events_are_ordered_and_carry_required_fields(prompt, mocked):
    """Failure caught: events lack seq/stage/message/ts or seq is not
    increasing, breaking the progress UI's ordered rendering."""
    run_id = run_registry.start_run(prompt.id)
    record = _wait_for(run_id)
    events = record["events"]

    assert events, "expected at least one progress event"
    for i, event in enumerate(events):
        assert event["seq"] == i + 1
        assert isinstance(event["stage"], str) and event["stage"]
        assert isinstance(event["message"], str)
        assert event["ts"]
    seqs = [e["seq"] for e in events]
    assert seqs == sorted(seqs)


def test_registry_event_list_is_bounded_at_200(prompt, monkeypatch):
    """Failure caught: an unbounded event list grows without limit for runs
    with many articles; only the last 200 events must be kept."""
    from app import llm_service, searxng_client

    monkeypatch.setattr(searxng_client, "search_news", lambda query, max_results=20: _articles(300))
    monkeypatch.setattr(llm_service, "dedupe_and_rank", lambda articles, query, **kw: articles)

    run_id = run_registry.start_run(prompt.id)
    record = _wait_for(run_id)

    assert len(record["events"]) <= 200
    # Bound keeps the most recent events: seq must not restart or reset.
    assert record["events"][-1]["seq"] == max(e["seq"] for e in record["events"])


# --- registry: error path ---------------------------------------------------


def test_start_run_records_error_status_and_message(prompt, monkeypatch):
    """Failure caught: a failing pipeline leaves the run stuck in 'running'
    or loses the error text, so the UI cannot show why the digest failed."""
    from app import searxng_client

    def boom(query, max_results=20):
        raise SearXNGError("instance down")

    monkeypatch.setattr(searxng_client, "search_news", boom)

    run_id = run_registry.start_run(prompt.id)
    record = _wait_for(run_id)

    assert record["status"] == "error"
    assert "instance down" in record["error"]
    assert record["events"][-1]["stage"] == "error"
    assert "instance down" in record["events"][-1]["message"]


def test_get_run_unknown_id_returns_none():
    assert run_registry.get_run(12345) is None


# --- pipeline progress callback -------------------------------------------


def test_run_digest_progress_callback_receives_stage_events(prompt, monkeypatch):
    """The optional callback sees search_started -> articles_found(2) ->
    ranking_done(2) -> ... -> done(summary_id) in order. Catches stages not
    emitted, emitted out of order, or wrong counts in the message."""
    from app import agentic_loop, bias_service, llm_service, searxng_client

    monkeypatch.setattr(searxng_client, "search_news", lambda query, max_results=20: _articles(2))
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

    events = []
    result = pipeline.run_digest(prompt.id, progress=lambda stage, message: events.append((stage, message)))

    stages = [stage for stage, _ in events]
    assert stages[0] == "search_started"
    assert stages[-1] == "done"
    assert "articles_found" in stages
    assert "ranking_done" in stages
    assert stages.index("articles_found") < stages.index("ranking_done")
    assert stages.index("ranking_done") < stages.index("done")
    assert str(dict(events)["articles_found"]) == "2"
    assert str(dict(events)["done"]) == str(result["summary_id"])


def test_run_digest_error_emits_error_event_and_still_raises(prompt, monkeypatch):
    """Error policy unchanged: the callback gets an 'error' event AND the
    exception is still re-raised for the scheduler caller."""
    from app import searxng_client

    def boom(query, max_results=20):
        raise SearXNGError("instance down")

    monkeypatch.setattr(searxng_client, "search_news", boom)

    events = []
    with pytest.raises(SearXNGError):
        pipeline.run_digest(prompt.id, progress=lambda stage, message: events.append((stage, message)))

    assert events[-1][0] == "error"
    assert "instance down" in events[-1][1]


def test_run_digest_without_callback_matches_scheduler_call_signature(prompt, mocked):
    """run_digest(prompt_id) alone (the scheduler's exact call) still works
    and returns the unchanged dict shape."""
    result = pipeline.run_digest(prompt.id)
    assert result["content"] == "Digest text"
    assert result["summary_id"] >= 1


def test_progress_callback_exception_does_not_break_digest(prompt, mocked):
    """A crashing UI callback must not abort the digest run (the registry
    wraps callbacks anyway; the pipeline itself must tolerate this)."""
    def bad_callback(stage, message):
        raise RuntimeError("ui gone")

    result = pipeline.run_digest(prompt.id, progress=bad_callback)
    assert result["content"] == "Digest text"