"""SearXNG JSON search client with source-exclusion filtering.

Public API (used by downstream tasks T5/T6/T7):
- Article: dataclass with title, url, domain, content_snippet, published_date.
- SearXNGError: raised on connection/HTTP failure.
- search_news(query, max_results=20) -> list[Article]: query the configured
  SearXNG instance (settings key "searxng_url"), excluding domains marked
  excluded=1 in the sources table.
"""

from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlparse

import httpx

from app import db, settings_service

TIMEOUT_SECONDS = 15.0


class SearXNGError(Exception):
    """Raised when the SearXNG instance is unreachable or returns an error."""


class SearXNGHTTPError(SearXNGError):
    """Raised when the instance responds with an HTTP error status."""

    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


@dataclass
class Article:
    title: str
    url: str
    domain: str
    content_snippet: str
    published_date: Optional[str] = None


def _excluded_domains() -> set:
    """Domains with excluded=1 in the sources table."""
    with db.get_connection() as conn:
        rows = conn.execute("SELECT domain FROM sources WHERE excluded = 1").fetchall()
    return {row["domain"].lower() for row in rows}


def _domain_of(url: str) -> str:
    host = urlparse(url).hostname or ""
    return host.lower()


def _fetch(url: str, params: dict) -> list:
    """GET /search once; return the raw results list. Raises SearXNGError."""
    try:
        resp = httpx.Client().get(url, params=params, timeout=TIMEOUT_SECONDS)
    except httpx.HTTPError as exc:
        raise SearXNGError(f"SearXNG request failed: {exc}") from exc
    if resp.status_code >= 400:
        raise SearXNGHTTPError(
            f"SearXNG instance {url!r} returned HTTP {resp.status_code}",
            status_code=resp.status_code,
        )
    try:
        payload = resp.json()
    except ValueError as exc:
        raise SearXNGError(f"SearXNG returned invalid JSON: {exc}") from exc
    return payload.get("results", [])


def _to_article(raw: dict) -> Article:
    return Article(
        title=raw.get("title", ""),
        url=raw.get("url", ""),
        domain=_domain_of(raw.get("url", "")),
        content_snippet=raw.get("content", ""),
        published_date=raw.get("publishedDate") or raw.get("published_date"),
    )


def search_news(query: str, max_results: int = 20) -> list:
    """Search news via the configured SearXNG instance.

    Tries categories=news first; if the instance responds 4xx or returns no
    results, retries without the categories parameter. Results from domains
    marked excluded in the sources table are dropped.
    """
    base_url = settings_service.get_setting("searxng_url").rstrip("/")
    search_url = f"{base_url}/search"
    params = {"q": query, "format": "json"}

    with_categories = dict(params, categories="news")
    try:
        results = _fetch(search_url, with_categories)
    except SearXNGHTTPError as exc:
        if exc.status_code >= 500:
            raise  # 5xx is not retried; surface as SearXNGError
        results = []  # 4xx: instance lacks news category, retry without it
    if not results:
        results = _fetch(search_url, params)

    excluded = _excluded_domains()
    articles = []
    for raw in results:
        article = _to_article(raw)
        if article.domain in excluded:
            continue
        articles.append(article)
        if len(articles) >= max_results:
            break
    return articles