"""Smoke tests for the web UI pages and the T7 API endpoints.

Mocks the bias LLM call where needed so no network traffic occurs.
"""

import pytest
from fastapi.testclient import TestClient

from app import bias_service, prompts, settings_service


@pytest.fixture()
def client(db_path):
    from app.main import create_app

    with TestClient(create_app()) as c:
        yield c


# --- Pages ---------------------------------------------------------------


def test_dashboard_page(client, db_path):
    prompts.create_prompt("climate", "09:00")
    resp = client.get("/")
    assert resp.status_code == 200
    assert "climate" in resp.text


def test_prompt_form_pages(client, db_path):
    p = prompts.create_prompt("climate", "09:00")
    assert client.get("/prompts/new").status_code == 200
    resp = client.get(f"/prompts/{p.id}/edit")
    assert resp.status_code == 200
    assert "climate" in resp.text


def test_summary_page(client, db_path):
    from app.db import get_connection

    p = prompts.create_prompt("climate", "09:00")
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO summaries (prompt_id, content, agreed_claims_json, sources_json) "
            "VALUES (?, 'Digest text', ?, ?)",
            (
                p.id,
                '[{"claim": "c1", "sources": ["reuters.com"], "confidence": 0.9}]',
                '[{"domain": "reuters.com", "bias": {"bias": "center"}, "url": "https://reuters.com/a"}]',
            ),
        )
        conn.commit()
        sid = cur.lastrowid
    resp = client.get(f"/summaries/{sid}")
    assert resp.status_code == 200
    assert "Digest text" in resp.text
    assert "c1" in resp.text


def test_sources_page(client, db_path):
    bias_service.ensure_source("reuters.com")
    resp = client.get("/sources")
    assert resp.status_code == 200
    assert "reuters.com" in resp.text


def test_settings_page(client, db_path):
    resp = client.get("/settings")
    assert resp.status_code == 200
    assert "searxng_url" in resp.text
    # Without ?saved=1 the confirmation must not render.
    assert "Saved." not in resp.text


def test_settings_page_saved_param_renders_confirmation(client, db_path):
    resp = client.get("/settings?saved=1")
    assert resp.status_code == 200
    assert "Saved." in resp.text


# --- API: settings -------------------------------------------------------


def test_settings_api_get_and_post(client, db_path):
    resp = client.get("/api/settings")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {
        "searxng_url", "openai_api_key", "openai_base_url",
        "chat_model", "embedding_model",
    }

    resp = client.post("/api/settings", json={"chat_model": "gpt-test"})
    assert resp.status_code == 200
    assert settings_service.get_setting("chat_model") == "gpt-test"
    # Untouched keys keep their previous values.
    assert resp.json()["searxng_url"] == settings_service.DEFAULTS["searxng_url"]


def test_settings_api_post_ignores_unknown_keys(client, db_path):
    resp = client.post("/api/settings", json={"bogus": "x", "chat_model": "m"})
    assert resp.status_code == 200
    assert settings_service.get_setting("chat_model") == "m"


# --- API: sources --------------------------------------------------------


def test_sources_api_list(client, db_path):
    bias_service.ensure_source("reuters.com")
    resp = client.get("/api/sources")
    assert resp.status_code == 200
    body = resp.json()
    assert body[0]["domain"] == "reuters.com"
    assert body[0]["bias"]["bias"] == "center"
    assert body[0]["excluded"] is False


def test_sources_api_exclude_toggle(client, db_path):
    bias_service.ensure_source("cnn.com")
    resp = client.post("/api/sources/cnn.com/exclude", json={"excluded": True})
    assert resp.status_code == 200
    assert bias_service.list_sources()[0]["excluded"] is True

    resp = client.post("/api/sources/cnn.com/exclude", json={"excluded": False})
    assert resp.status_code == 200
    assert bias_service.list_sources()[0]["excluded"] is False


def test_sources_api_assess_uses_mocked_llm(client, db_path, monkeypatch):
    monkeypatch.setattr(
        bias_service.llm_service,
        "chat",
        lambda messages, **kw: '{"bias": "right", "media_bias_factuality_rating": "low", "notes": "mocked"}',
    )
    resp = client.post("/api/sources/example.com/assess")
    assert resp.status_code == 200
    body = resp.json()
    assert body["bias"]["bias"] == "right"
    assert body["bias"]["notes"] == "mocked"
    # Cached in sources table.
    listed = {s["domain"]: s for s in bias_service.list_sources()}
    assert listed["example.com"]["bias"]["bias"] == "right"


# --- API: prompt edit data ----------------------------------------------


def test_prompt_edit_data_api(client, db_path):
    p = prompts.create_prompt("climate", "09:00")
    resp = client.get(f"/api/prompts/{p.id}/edit")
    assert resp.status_code == 200
    body = resp.json()
    assert body["topic"] == "climate"
    assert body["run_time"] == "09:00"
    assert body["enabled"] is True

    assert client.get("/api/prompts/999/edit").status_code == 404