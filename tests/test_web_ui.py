"""Tests for the JSON API and the built SPA serving.

Covers the new dashboard/prompt JSON endpoints, summary response shape
(including backward compatibility with old persisted rows), settings and
sources endpoints, and the SPA catch-all route. The bias LLM call is
mocked where needed so no network traffic occurs.
"""

import json

import pytest
from fastapi.testclient import TestClient

from app import bias_service, prompts, settings_service


@pytest.fixture()
def client(db_path):
    from app.main import create_app

    with TestClient(create_app()) as c:
        yield c


# --- SPA serving ---------------------------------------------------------


def test_spa_catch_all_returns_index_html(client, db_path):
    for path in ["/", "/prompts/new", "/prompts/3/edit", "/summaries/1", "/sources", "/settings", "/no/such/page"]:
        resp = client.get(path)
        assert resp.status_code == 200, path
        assert "text/html" in resp.headers["content-type"]
        assert "id=\"root\"" in resp.text


def test_api_404s_do_not_fall_through_to_spa(client, db_path):
    assert client.get("/api/summaries/999").status_code == 404


def _built_js_assets():
    from pathlib import Path

    ui_dir = Path(__file__).resolve().parent.parent / "app" / "static" / "ui"
    return sorted((ui_dir / "assets").glob("index-*.js"))


def test_built_frontend_assets_are_served_at_site_root(client, db_path):
    """The Vite build output under app/static/ui is reachable at /assets/*,
    because the SPA is served from the site root (vite base is '/')."""
    assets = _built_js_assets()
    if not assets:
        pytest.skip("frontend not built (app/static/ui/assets missing)")
    resp = client.get(f"/assets/{assets[0].name}")
    assert resp.status_code == 200
    assert "javascript" in resp.headers["content-type"]


def test_missing_asset_under_assets_returns_spa_not_404(client, db_path):
    """Unknown /assets/* paths fall back to the SPA index (client routing),
    never a bare static-file 404."""
    resp = client.get("/assets/does-not-exist.js")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "id=\"root\"" in resp.text


def test_health_and_api_work_with_root_ui_mount(client, db_path):
    """The root StaticFiles mount must not shadow API routes."""
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/api/dashboard").status_code == 200


def test_root_index_serves_built_spa(client, db_path):
    """GET / returns the built index.html when the frontend is built."""
    from pathlib import Path

    ui_dir = Path(__file__).resolve().parent.parent / "app" / "static" / "ui"
    if not (ui_dir / "index.html").exists():
        pytest.skip("frontend not built (app/static/ui missing)")
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "<div id=\"root\">" in resp.text


# --- API: dashboard ------------------------------------------------------


def test_dashboard_api(client, db_path):
    from app.db import get_connection

    p = prompts.create_prompt("climate", "09:00")
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO summaries (prompt_id, content) VALUES (?, 'Digest text')",
            (p.id,),
        )
        conn.commit()
        sid = cur.lastrowid

    resp = client.get("/api/dashboard")
    assert resp.status_code == 200
    body = resp.json()
    assert [pr["topic"] for pr in body["prompts"]] == ["climate"]
    assert body["prompts"][0]["enabled"] is True
    assert len(body["recent_summaries"]) == 1
    recent = body["recent_summaries"][0]
    assert recent["id"] == sid
    assert recent["prompt_id"] == p.id
    assert recent["topic"] == "climate"
    assert recent["generated_at"]


# --- API: prompt create/update/get ---------------------------------------


def test_prompt_create_api(client, db_path):
    resp = client.post("/api/prompts", json={"topic": "AI regulation", "run_time": "08:30", "enabled": True})
    assert resp.status_code == 200
    body = resp.json()
    assert body["topic"] == "AI regulation"
    assert body["run_time"] == "08:30"
    assert body["enabled"] is True


def test_prompt_create_rejects_bad_run_time(client, db_path):
    resp = client.post("/api/prompts", json={"topic": "x", "run_time": "25:00"})
    assert resp.status_code == 422


def test_prompt_update_api(client, db_path):
    p = prompts.create_prompt("climate", "09:00")
    resp = client.post(f"/api/prompts/{p.id}/update", json={"topic": "renewables", "run_time": "07:15", "enabled": False})
    assert resp.status_code == 200
    body = resp.json()
    assert body["topic"] == "renewables"
    assert body["run_time"] == "07:15"
    assert body["enabled"] is False
    assert client.post("/api/prompts/999/update", json={"topic": "x"}).status_code == 404


def test_prompt_get_api(client, db_path):
    p = prompts.create_prompt("climate", "09:00")
    resp = client.get(f"/api/prompts/{p.id}")
    assert resp.status_code == 200
    assert resp.json()["topic"] == "climate"
    assert client.get("/api/prompts/999").status_code == 404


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


# --- API: summary response shape -----------------------------------------


def _insert_summary(p, claims, sources):
    from app.db import get_connection

    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO summaries (prompt_id, content, agreed_claims_json, sources_json) "
            "VALUES (?, 'Digest text', ?, ?)",
            (p.id, json.dumps(claims), json.dumps(sources)),
        )
        conn.commit()
        return cur.lastrowid


def test_summary_api_returns_full_claim_contract(client, db_path):
    """New persisted shape: resolved source objects + reasoning pass through."""
    p = prompts.create_prompt("climate", "09:00")
    sid = _insert_summary(
        p,
        [{
            "claim": "c1",
            "confidence": 0.9,
            "reasoning": "Two independent outlets agree.",
            "sources": [{
                "domain": "reuters.com",
                "url": "https://reuters.com/a",
                "title": "A",
                "bias": {"bias": "center", "media_bias_factuality_rating": "high", "notes": "n"},
            }],
        }],
        [{"domain": "reuters.com", "bias": {"bias": "center"}, "url": "https://reuters.com/a"}],
    )
    body = client.get(f"/api/summaries/{sid}").json()
    claim = body["agreed_claims"][0]
    assert claim["claim"] == "c1"
    assert claim["confidence"] == 0.9
    assert claim["reasoning"] == "Two independent outlets agree."
    assert claim["sources"][0]["domain"] == "reuters.com"
    assert claim["sources"][0]["title"] == "A"
    assert claim["sources"][0]["bias"]["bias"] == "center"
    assert body["sources"][0]["domain"] == "reuters.com"
    # Legacy rows without author markers must not fail; readers tolerate absent keys.
    assert "author" not in claim["sources"][0]


def test_summary_api_resolves_legacy_index_sources(client, db_path):
    """Old rows whose claim sources are article indices resolve via the
    persisted top-level sources list (bias attached, no reasoning blurb)."""
    p = prompts.create_prompt("climate", "09:00")
    sid = _insert_summary(
        p,
        [{"claim": "c1", "sources": [0], "confidence": 0.8}],
        [{
            "domain": "apnews.com",
            "bias": {"bias": "center", "media_bias_factuality_rating": "high", "notes": "wire"},
            "url": "https://apnews.com/x",
        }],
    )
    body = client.get(f"/api/summaries/{sid}").json()
    claim = body["agreed_claims"][0]
    assert claim.get("reasoning") in (None, "")
    src = claim["sources"][0]
    assert src["domain"] == "apnews.com"
    assert src["url"] == "https://apnews.com/x"
    assert src["bias"]["bias"] == "center"


def test_summary_api_legacy_string_sources_degrade(client, db_path):
    """Old rows whose claim sources are plain strings still render."""
    p = prompts.create_prompt("climate", "09:00")
    sid = _insert_summary(
        p,
        [{"claim": "c1", "sources": ["example.com"], "confidence": 0.5}],
        [],
    )
    body = client.get(f"/api/summaries/{sid}").json()
    src = body["agreed_claims"][0]["sources"][0]
    assert src["domain"] == "example.com"
    assert not src.get("bias")