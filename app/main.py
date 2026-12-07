"""FastAPI app factory and entrypoint.

Run with: uvicorn app.main:app

Routes (T6):
- GET  /health
- POST /api/prompts/{id}/run      -> run the digest synchronously
- GET  /api/prompts/{id}/summaries -> stored summaries for a prompt
- GET  /api/summaries/{id}        -> full summary with sources + bias

Routes (T7 web UI):
- GET  /                          -> dashboard (prompts + recent summaries)
- GET  /prompts/new               -> create-prompt form
- POST /prompts/new               -> save new prompt
- GET  /prompts/{id}/edit         -> edit-prompt form
- POST /prompts/{id}/edit        -> save prompt edits
- GET  /summaries/{id}            -> summary view page
- GET  /sources                   -> sources page with bias info
- GET  /settings                  -> settings form
- POST /settings                  -> save settings
- GET  /api/settings              -> all settings as JSON
- POST /api/settings              -> update settings (JSON body)
- GET  /api/sources               -> list sources with bias
- POST /api/sources/{domain}/exclude -> {excluded: bool}
- POST /api/sources/{domain}/assess  -> LLM bias assessment
- GET  /api/prompts/{id}/edit     -> prompt fields as JSON
- POST /api/prompts/{id}/delete   -> delete prompt
- POST /api/prompts/{id}/toggle   -> toggle enabled flag
"""

import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app import bias_service, pipeline, prompts, settings_service
from app.db import get_connection, init_db
from app.scheduler import DigestScheduler

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
_STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    scheduler = DigestScheduler()
    scheduler.start()
    app.state.scheduler = scheduler
    try:
        yield
    finally:
        scheduler.shutdown()


def _row_to_summary(row) -> dict:
    try:
        agreed = json.loads(row["agreed_claims_json"])
    except (TypeError, ValueError):
        agreed = []
    return {
        "id": row["id"],
        "prompt_id": row["prompt_id"],
        "generated_at": row["generated_at"],
        "content": row["content"],
        "agreed_claims": agreed,
    }


def create_app() -> FastAPI:
    app = FastAPI(title="News Digest", lifespan=lifespan)
    templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    # --- Web UI pages ----------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request):
        with get_connection() as conn:
            summary_rows = conn.execute(
                "SELECT id, prompt_id, generated_at FROM summaries ORDER BY id DESC LIMIT 10"
            ).fetchall()
        return templates.TemplateResponse(
            request,
            "dashboard.html",
            {
                "prompts": prompts.list_prompts(),
                "summaries": [dict(r) for r in summary_rows],
            },
        )

    @app.get("/prompts/new", response_class=HTMLResponse)
    def prompt_form_new(request: Request):
        return templates.TemplateResponse(
            request,
            "prompt_form.html",
            {"prompt": None, "action": "New", "form_action": "/prompts/new"},
        )

    @app.post("/prompts/new")
    def prompt_create(topic: str = Form(...), run_time: str = Form(...), enabled: str = Form(None)):
        try:
            prompts.create_prompt(topic, run_time, enabled=bool(enabled))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        return RedirectResponse("/", status_code=303)

    @app.get("/prompts/{prompt_id}/edit", response_class=HTMLResponse)
    def prompt_form_edit(request: Request, prompt_id: int):
        prompt = prompts.get_prompt(prompt_id)
        if prompt is None:
            raise HTTPException(status_code=404, detail="Prompt not found")
        return templates.TemplateResponse(
            request,
            "prompt_form.html",
            {"prompt": prompt, "action": "Edit", "form_action": f"/prompts/{prompt_id}/edit"},
        )

    @app.post("/prompts/{prompt_id}/edit")
    def prompt_update(prompt_id: int, topic: str = Form(...), run_time: str = Form(...), enabled: str = Form(None)):
        try:
            prompts.update_prompt(prompt_id, topic=topic, run_time=run_time, enabled=bool(enabled))
        except KeyError:
            raise HTTPException(status_code=404, detail="Prompt not found")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        return RedirectResponse("/", status_code=303)

    @app.get("/summaries/{summary_id}", response_class=HTMLResponse)
    def summary_page(request: Request, summary_id: int):
        with get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM summaries WHERE id = ?", (summary_id,)
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Summary not found")
        summary = _row_to_summary(row)
        try:
            summary["sources"] = json.loads(row["sources_json"])
        except (TypeError, ValueError):
            summary["sources"] = []
        # Rejected claims are not persisted; derive them from the run log if possible.
        summary["rejected_claims"] = []
        return templates.TemplateResponse(request, "summary.html", {"summary": summary})

    @app.get("/sources", response_class=HTMLResponse)
    def sources_page(request: Request):
        return templates.TemplateResponse(
            request, "sources.html", {"sources": bias_service.list_sources()}
        )

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request):
        return templates.TemplateResponse(
            request,
            "settings.html",
            {
                "settings": settings_service.get_all_settings(),
                "saved": request.query_params.get("saved") == "1",
            },
        )

    @app.post("/settings")
    def settings_save(
        searxng_url: str = Form(""),
        openai_api_key: str = Form(""),
        openai_base_url: str = Form(""),
        chat_model: str = Form(""),
        embedding_model: str = Form(""),
    ):
        for key, value in {
            "searxng_url": searxng_url,
            "openai_api_key": openai_api_key,
            "openai_base_url": openai_base_url,
            "chat_model": chat_model,
            "embedding_model": embedding_model,
        }.items():
            settings_service.set_setting(key, value)
        return RedirectResponse("/settings?saved=1", status_code=303)

    # --- API: settings ----------------------------------------------------

    @app.get("/api/settings")
    def api_settings_get():
        return settings_service.get_all_settings()

    @app.post("/api/settings")
    def api_settings_post(payload: dict):
        for key, value in payload.items():
            if key in settings_service.DEFAULTS:
                settings_service.set_setting(key, value)
        return settings_service.get_all_settings()

    # --- API: sources ------------------------------------------------------

    @app.get("/api/sources")
    def api_sources_list():
        return bias_service.list_sources()

    @app.post("/api/sources/{domain}/exclude")
    def api_source_exclude(domain: str, payload: dict):
        excluded = bool(payload.get("excluded", False))
        bias_service.ensure_source(domain)
        bias_service.set_excluded(domain, excluded)
        return {"domain": domain, "excluded": excluded}

    @app.post("/api/sources/{domain}/assess")
    def api_source_assess(domain: str):
        return {"domain": domain, "bias": bias_service.assess_bias(domain)}

    # --- API: prompt helpers ------------------------------------------------

    @app.get("/api/prompts/{prompt_id}/edit")
    def api_prompt_edit(prompt_id: int):
        prompt = prompts.get_prompt(prompt_id)
        if prompt is None:
            raise HTTPException(status_code=404, detail="Prompt not found")
        return {
            "id": prompt.id,
            "topic": prompt.topic,
            "run_time": prompt.run_time,
            "enabled": prompt.enabled,
        }

    @app.post("/api/prompts/{prompt_id}/delete")
    def api_prompt_delete(prompt_id: int):
        try:
            prompts.delete_prompt(prompt_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Prompt not found")
        return {"deleted": prompt_id}

    @app.post("/api/prompts/{prompt_id}/toggle")
    def api_prompt_toggle(prompt_id: int):
        try:
            prompt = prompts.update_prompt(prompt_id)  # no fields -> toggles enabled
        except KeyError:
            raise HTTPException(status_code=404, detail="Prompt not found")
        return {"id": prompt.id, "enabled": prompt.enabled}

    @app.post("/api/prompts/{prompt_id}/run")
    def run_prompt(prompt_id: int):
        if prompts.get_prompt(prompt_id) is None:
            raise HTTPException(status_code=404, detail="Prompt not found")
        try:
            return pipeline.run_digest(prompt_id)
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Digest failed: {exc}")

    @app.get("/api/prompts/{prompt_id}/summaries")
    def list_summaries(prompt_id: int):
        if prompts.get_prompt(prompt_id) is None:
            raise HTTPException(status_code=404, detail="Prompt not found")
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT * FROM summaries WHERE prompt_id = ? ORDER BY id DESC",
                (prompt_id,),
            ).fetchall()
        return [_row_to_summary(r) for r in rows]

    @app.get("/api/summaries/{summary_id}")
    def get_summary(summary_id: int):
        with get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM summaries WHERE id = ?", (summary_id,)
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Summary not found")
        summary = _row_to_summary(row)
        try:
            summary["sources"] = json.loads(row["sources_json"])
        except (TypeError, ValueError):
            summary["sources"] = []
        return summary

    return app


app = create_app()