"""End-to-end digest pipeline: search -> dedupe/rank -> bias -> agentic loop -> persist.

Public API (used by T6 scheduler and T7 web UI):
- run_digest(prompt_id) -> dict:
    {
        "summary_id": int,
        "content": str,
        "agreed_claims": [{claim, sources, confidence}, ...],
        "sources": [{domain, bias: dict, url}, ...],
        "rejected_claims": [{claim, reason}, ...],
    }

Error policy: on any failure a runs row with status='error' is recorded and
the exception is re-raised (callers decide how to surface it).
"""

import json
import traceback

from app import agentic_loop, bias_service, llm_service, prompts, searxng_client
from app.db import get_connection


def _record_run(prompt_id: int, status: str, log: str) -> None:
    with get_connection() as conn:
        conn.execute(
            "INSERT INTO runs (prompt_id, status, log) VALUES (?, ?, ?)",
            (prompt_id, status, log),
        )
        conn.commit()


def _persist_summary(prompt_id: int, content: str, agreed_claims: list, sources: list) -> int:
    """Insert the summary row; returns its id."""
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO summaries (prompt_id, content, agreed_claims_json, sources_json) "
            "VALUES (?, ?, ?, ?)",
            (prompt_id, content, json.dumps(agreed_claims), json.dumps(sources)),
        )
        conn.commit()
    return cur.lastrowid


def run_digest(prompt_id: int) -> dict:
    """Run the full digest pipeline for a prompt and persist the result."""
    prompt = prompts.get_prompt(prompt_id)
    if prompt is None:
        raise KeyError(f"Prompt {prompt_id} not found")

    try:
        articles = searxng_client.search_news(prompt.topic)
        kept = llm_service.dedupe_and_rank(articles, prompt.topic)

        sources = []
        seen_domains = set()
        for article in kept:
            bias_service.ensure_source(article.domain)
            if article.domain not in seen_domains:
                seen_domains.add(article.domain)
                sources.append({
                    "domain": article.domain,
                    "bias": bias_service.get_bias(article.domain),
                    "url": article.url,
                })

        loop_result = agentic_loop.run_agentic_loop(kept, prompt.topic)
        summary_id = _persist_summary(
            prompt_id,
            loop_result["summary"],
            loop_result["agreed_claims"],
            sources,
        )
        _record_run(prompt_id, "ok", f"summary_id={summary_id}")
        return {
            "summary_id": summary_id,
            "content": loop_result["summary"],
            "agreed_claims": loop_result["agreed_claims"],
            "sources": sources,
            "rejected_claims": loop_result["rejected_claims"],
        }
    except Exception as exc:
        _record_run(prompt_id, "error", f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}")
        raise