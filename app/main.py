"""FastAPI app factory and entrypoint.

Run with: uvicorn app.main:app

The UI is a React SPA built by Vite into app/static/ui and served by this
app from the site root (vite base is '/'): the build output is mounted at
"/" so /assets/* resolve, while API routes registered earlier take
precedence. The root mount falls back to serving the SPA index for GET
paths with no matching file, so client-side routing keeps working.
"""

import json
from contextlib import asynccontextmanager
from pathlib import Path

import starlette.exceptions
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import bias_service, markdown_render
from app import prompts, run_registry, settings_service
from app.db import get_connection, init_db
from app.scheduler import DigestScheduler

_STATIC_DIR = Path(__file__).parent / "static"
_UI_DIR = _STATIC_DIR / "ui"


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


class PromptPayload(BaseModel):
    topic: str = ""
    run_time: str = "09:00"
    enabled: bool = True


# Update payload keeps omitted fields as None so they are left unchanged
# (prompts.update_prompt only applies fields that are not None).
class PromptUpdate(BaseModel):
    topic: str | None = None
    run_time: str | None = None
    enabled: bool | None = None


def _prompt_dict(p) -> dict:
    return {
        "id": p.id,
        "topic": p.topic,
        "run_time": p.run_time,
        "enabled": p.enabled,
        "created_at": p.created_at,
    }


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


def _resolve_legacy_claim_sources(claims, top_sources):
    """Upgrade old persisted claims whose sources are article indices or
    domain strings into {domain, url, title?, bias?} objects."""
    by_domain = {s.get("domain"): s for s in top_sources if isinstance(s, dict)}
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        resolved = []
        for src in claim.get("sources") or []:
            if isinstance(src, dict):
                resolved.append(src)
            elif isinstance(src, int) and 0 <= src < len(top_sources):
                top = top_sources[src]
                if isinstance(top, dict):
                    resolved.append(dict(top))
            elif isinstance(src, str):
                resolved.append({"domain": src})
        claim["sources"] = resolved
        claim.setdefault("reasoning", "")
    return claims


def create_app() -> FastAPI:
    app = FastAPI(title="News Digest", lifespan=lifespan)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/api/dashboard")
    def api_dashboard():
        with get_connection() as conn:
            rows = conn.execute(
                "SELECT s.id, s.prompt_id, s.generated_at, p.topic "
                "FROM summaries s LEFT JOIN prompts p ON p.id = s.prompt_id "
                "ORDER BY s.id DESC LIMIT 10"
            ).fetchall()
        recent = [
            {
                "id": r["id"],
                "prompt_id": r["prompt_id"],
                "topic": r["topic"] or "",
                "generated_at": r["generated_at"],
            }
            for r in rows
        ]
        return {"prompts": [_prompt_dict(p) for p in prompts.list_prompts()],
                "recent_summaries": recent}

    @app.get("/api/settings")
    def api_settings_get():
        return settings_service.get_all_settings()

    @app.post("/api/settings")
    def api_settings_post(payload: dict):
        for key, value in payload.items():
            if key in settings_service.DEFAULTS:
                settings_service.set_setting(key, value)
        return settings_service.get_all_settings()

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

    @app.get("/api/prompts/{prompt_id}")
    def api_prompt_get(prompt_id: int):
        prompt = prompts.get_prompt(prompt_id)
        if prompt is None:
            raise HTTPException(status_code=404, detail="Prompt not found")
        return _prompt_dict(prompt)

    @app.post("/api/prompts")
    def api_prompt_create(payload: PromptPayload):
        try:
            prompt = prompts.create_prompt(payload.topic, payload.run_time, payload.enabled)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        return _prompt_dict(prompt)

    @app.post("/api/prompts/{prompt_id}/update")
    def api_prompt_update(prompt_id: int, payload: PromptUpdate):
        try:
            prompt = prompts.update_prompt(
                prompt_id, topic=payload.topic, run_time=payload.run_time, enabled=payload.enabled
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="Prompt not found")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        return _prompt_dict(prompt)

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
        """Start a background digest run and return immediately; poll
        GET /api/runs/{run_id} for progress and the final result."""
        if prompts.get_prompt(prompt_id) is None:
            raise HTTPException(status_code=404, detail="Prompt not found")
        run_id = run_registry.start_run(prompt_id)
        return {"run_id": run_id, "status": "running"}

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str):
        record = run_registry.get_run(run_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Run not found")
        return record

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
        summary["rejected_claims"] = []
        summary["agreed_claims"] = _resolve_legacy_claim_sources(
            summary["agreed_claims"], summary["sources"]
        )
        # Pre-rendered HTML so the SPA needs no markdown parser; `content`
        # stays intact for backward compatibility with older rows/UI.
        summary["content_html"] = markdown_render.render_summary_html(
            row["content"], summary["sources"]
        )
        return summary

    # --- SPA serving -------------------------------------------------------

    def spa_response():
        index = _UI_DIR / "index.html"
        if index.is_file():
            return FileResponse(str(index), media_type="text/html")
        # Pre-build fallback so API-only deployments and tests still work.
        return HTMLResponse(
            "<!doctype html><html><head><title>News Digest</title></head>"
            "<body><div id=\"root\"></div></body></html>"
        )

    class _SpaStaticFiles(StaticFiles):
        """Static files that fall back to the SPA index when a GET/HEAD
        request has no matching file, so client-side routing keeps working
        while real assets (e.g. /assets/index-*.js) still win. Mounted at
        the site root after all API routes, which take precedence."""

        async def __call__(self, scope, receive, send):
            try:
                await super().__call__(scope, receive, send)
            except starlette.exceptions.HTTPException as exc:
                if exc.status_code == 404 and scope.get("method") in ("GET", "HEAD"):
                    response = spa_response()
                    await response(scope, receive, send)
                else:
                    raise

    if _UI_DIR.is_dir():
        # Root mount so the Vite build's absolute /assets/* URLs resolve.
        app.mount("/", _SpaStaticFiles(directory=str(_UI_DIR)), name="ui")

    return app


app = create_app()