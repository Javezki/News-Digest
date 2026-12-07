# News Digest App

Generates daily news digests for user-defined topics. Articles are fetched from a self-hosted [SearXNG](https://docs.searxng.org/) instance, deduplicated and ranked by an LLM, then summarized through a bounded researcher/critic agentic loop: the researcher proposes claims and a draft summary, the critic tries to disprove each claim, and only agreed claims make it into the final digest. Source domains get bias assessments, and excluded domains are filtered out.

## Architecture

```
app/
  main.py            FastAPI app factory, web UI + JSON API routes
  db.py              SQLite layer (prompts, settings, summaries, sources, runs)
  settings_service.py  key/value settings with defaults
  prompts.py         prompt CRUD (topic, run_time, enabled)
  searxng_client.py  SearXNG search (format=json)
  llm_service.py     OpenAI chat/embeddings, dedupe_and_rank
  bias_service.py    per-domain bias assessment, exclusion flags
  agentic_loop.py    researcher/critic loop, agreement-gated claims
  pipeline.py        search -> dedupe/rank -> bias -> loop -> persist
  scheduler.py       APScheduler BackgroundScheduler, daily cron per prompt
  templates/         Jinja2 pages (dashboard, prompt form, summary, sources, settings)
  static/            CSS/JS (run-now, delete, toggle buttons)
```

Pipeline flow (`app/pipeline.py`): `search_news` -> `dedupe_and_rank` -> `ensure_source`/`get_bias` per article -> `run_agentic_loop` -> persist summary + run log.

## Setup

Requires Python 3 with pip.

```bash
pip install -r requirements.txt
```

Dependencies: fastapi, uvicorn, apscheduler, httpx, openai, jinja2, pytest.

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

```bash
python -m uvicorn app.main:app
```

Then open http://127.0.0.1:8000.

- **Dashboard (`/`)**: list of prompts with **Run now**, delete, and enable/disable toggle; recent summaries.
- **New/Edit prompt**: topic + daily run time (`HH:MM`) + enabled flag.
- **Summary page (`/summaries/{id}`)**: digest content, agreed claims, and sources.
- **Sources page (`/sources`)**: per-domain bias assessment; exclude/unexclude domains (excluded domains are skipped in future digests).
- **Settings page (`/settings`)**: configuration above.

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