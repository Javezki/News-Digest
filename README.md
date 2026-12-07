# News Digest App

Generates daily news digests for user-defined topics. Articles are fetched from a self-hosted [SearXNG](https://docs.searxng.org/) instance, deduplicated and ranked by an LLM, then summarized through a bounded researcher/critic agentic loop: the researcher proposes claims and a draft summary, the critic tries to disprove each claim, and only agreed claims make it into the final digest. Every claim carries a confidence rating with a plain-language reasoning blurb and resolved supporting sources (domain, article, article author, outlet bias, owner and funding markers). The web UI is a React + TypeScript single-page app (Vite) served by FastAPI alongside the JSON API.

## Architecture

```
app/
  main.py            FastAPI app factory: JSON API + serves the built SPA
  db.py              SQLite layer (prompts, settings, summaries, sources, runs)
  settings_service.py  key/value settings with defaults
  prompts.py         prompt CRUD (topic, run_time, enabled)
  searxng_client.py  SearXNG search (format=json)
  llm_service.py     OpenAI chat/embeddings, dedupe_and_rank
  bias_service.py    per-domain bias assessment, exclusion flags
  agentic_loop.py    researcher/critic loop; claims carry reasoning + resolved sources
  pipeline.py        search -> dedupe/rank -> bias -> loop -> persist
  scheduler.py       APScheduler BackgroundScheduler, daily cron per prompt
  static/ui/         Vite build output (generated; served at /ui, SPA catch-all at /)
frontend/
  src/               React 18 + TypeScript SPA (React Router, shared API types)
    pages/           Dashboard, PromptForm, SummaryPage, SourcesPage, SettingsPage
    api.ts           typed fetch wrappers for every JSON endpoint
    BiasBadge.tsx    the blue->red bias color scale used everywhere
    Popover.tsx      keyboard/mouse-accessible popover (claim sources + confidence)
```

Pipeline flow (`app/pipeline.py`): `search_news` -> `dedupe_and_rank` -> `ensure_source` + `ensure_assessed` (LLM bias assessment once per uncached, non-seed domain) + `assess_article_author` (once per article) -> `run_agentic_loop` -> persist summary + run log. Claims are persisted as `{claim, confidence, sources: [{domain, url, title, bias, author, author_notes}]}`; `GET /api/summaries/{id}` degrades gracefully for older rows whose claim sources were article indices or plain strings.

## Setup

Requires Python 3 with pip, and Node.js 18+ for the frontend.

```bash
pip install -r requirements.txt
cd frontend && npm install && npm run build   # outputs to app/static/ui
```

Backend dependencies: fastapi, uvicorn, apscheduler, httpx, openai, pytest.

## Configuration

Open the **Settings** page (`/settings`) after starting the app. Fields:

| Setting | Default | Purpose |
|---|---|---|
| `searxng_url` | `http://localhost:8080` | SearXNG base URL |
| `openai_api_key` | (empty) | API key for chat/embeddings |
| `openai_base_url` | (empty) | Optional OpenAI-compatible endpoint override |
| `chat_model` | (empty) | Model used for ranking, research, critique, bias assessment |
| `embedding_model` | (empty) | Embedding model used for dedupe similarity |

Settings are stored in SQLite and can also be read/updated via `GET/POST /api/settings`.

**SearXNG requirement:** the instance must have the `json` format enabled in its `settings.yml` (`search.formats`), since the client queries with `format=json`.

## Running

Build the frontend once (`npm run build` in `frontend/`), then:

```bash
python -m uvicorn app.main:app
```

Then open http://127.0.0.1:8000. FastAPI serves the SPA from `app/static/ui` and returns its index for all non-API paths, so client-side routing works. During frontend development, run `npm run dev` in `frontend/` for hot reload against the API.

- **Dashboard (`/`)**: list of prompts with **Run now**, delete, and enable/disable toggle; recent summaries.
- **New/Edit prompt**: topic + daily run time (`HH:MM`) + enabled flag.
- **Summary page (`/summaries/{id}`)**: digest narrative, checked claims with hover/focus popovers showing supporting sources (domain, article, bias badge, factuality, notes) and the confidence reasoning blurb; sources section with bias badges on entry.
- **Sources page (`/sources`)**: per-domain bias badge, factuality rating and notes, plus owner/funding markers from the bias assessment; exclude/unexclude domains (excluded domains are skipped in future digests); re-assess a domain on demand.
- **Settings page (`/settings`)**: configuration above.

The bias color scale (far-left blue through far-right red, distinct grey center) is the interface's central visual element and appears consistently on badges, popovers, and the Sources page.

## Scheduling

A `BackgroundScheduler` (APScheduler) starts with the app. Each **enabled** prompt gets a daily cron job at its `run_time` (`HH:MM`, local time). Jobs are resynced whenever the prompt list changes. **Run now** on the dashboard triggers the same pipeline synchronously via `POST /api/prompts/{id}/run`.

## Data storage

All state lives in a SQLite database: `news.db` in the repo root by default. Override the location with the `NEWS_DB` environment variable:

```powershell
$env:NEWS_DB = "C:\path\to\custom.db"   # PowerShell
```

Tables: `prompts`, `settings`, `summaries`, `sources`, `runs` (run log with status `ok`/`error`).

## Testing

```bash
python -m pytest tests -q
```