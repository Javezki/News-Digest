"""Background-run registry + polling endpoint tests.

Covers: POST /run returns {run_id, status:'running'} without waiting for the
digest; GET /api/runs/{run_id} shows incremental events while running, then
done with summary_id (or error with message); unknown run ids 404. The
pipeline is stubbed with a gate the test controls so the 'running' state is
deterministic.
"""

import threading

import pytest
from fastapi.testclient import TestClient

from app import prompts, run_registry


@pytest.fixture()
def client(db_path):
    from app.main import create_app

    with TestClient(create_app()) as c:
        yield c


@pytest.fixture()
def gated(monkeypatch):
    """Stub pipeline.run_digest inside a thread that waits on the test's gate."""
    gate = threading.Event()
    calls = []

    def fake_run_digest(prompt_id, progress=None):
        calls.append(prompt_id)
        if progress:
            progress("search_started", "searching")
            gate.wait(5)
            progress("articles_found", "2")
            progress("ranking_done", "2")
        if progress:
            progress("done", "summary_id=42")
        return {"summary_id": 42, "content": "Digest text", "agreed_claims": [],
                "sources": [], "rejected_claims": []}

    monkeypatch.setattr(run_registry.pipeline, "run_digest", fake_run_digest)
    return gate, calls


def test_run_endpoint_returns_run_id_immediately(client, gated, db_path):
    """POST /run must not wait for the digest; the run is 'running' while the
    gate is closed and completes once it opens. Catches a synchronous /run
    that blocks until the digest finishes."""
    gate, calls = gated
    p = prompts.create_prompt("climate", "09:00")

    resp = client.post(f"/api/prompts/{p.id}/run")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "running"
    assert isinstance(body["run_id"], str) and body["run_id"]

    record = client.get(f"/api/runs/{body['run_id']}").json()
    assert record["status"] == "running"
    assert record["prompt_id"] == p.id
    assert "search_started" in [e["stage"] for e in record["events"]]

    gate.set()
    record = _wait_done(client, body["run_id"])
    assert record["status"] == "done"
    assert record["summary_id"] == 42
    stages = [e["stage"] for e in record["events"]]
    # Incremental events are visible in the record before 'done'.
    assert stages.index("articles_found") < stages.index("ranking_done") < stages.index("done")
    for event in record["events"]:
        assert {"seq", "stage", "message", "ts"} <= set(event)
    assert calls == [p.id]


def test_run_endpoint_error_path_records_message(client, monkeypatch, db_path):
    """A failing digest surfaces as status 'error' with the message in the
    run record — the polling UI must not spin forever on failure."""
    def boom(prompt_id, progress=None):
        if progress:
            progress("search_started", "searching")
        raise RuntimeError("searxng unreachable")

    monkeypatch.setattr(run_registry.pipeline, "run_digest", boom)
    p = prompts.create_prompt("climate", "09:00")

    run_id = client.post(f"/api/prompts/{p.id}/run").json()["run_id"]
    record = _wait_done(client, run_id)
    assert record["status"] == "error"
    assert "searxng unreachable" in record["error"]


def test_run_endpoint_404_for_missing_prompt(client, gated, db_path):
    gate, calls = gated
    assert client.post("/api/prompts/999/run").status_code == 404


def test_get_run_unknown_id_returns_404(client, db_path):
    assert client.get("/api/runs/nope-404").status_code == 404


def _wait_done(client, run_id, timeout=10.0):
    import time

    deadline = timeout
    while deadline > 0:
        record = client.get(f"/api/runs/{run_id}").json()
        if record["status"] != "running":
            return record
        time.sleep(0.02)
        deadline -= 0.02
    raise AssertionError(f"run {run_id} did not finish within {timeout}s")