"""Tests for app.searxng_client (httpx mocked via monkeypatch)."""

import httpx
import pytest

from app import db, searxng_client
from app.searxng_client import Article, SearXNGError, search_news


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {"results": []}

    def json(self):
        return self._payload


def make_result(title, url, content="snippet", published=None):
    r = {"title": title, "url": url, "content": content}
    if published is not None:
        r["publishedDate"] = published
    return r


@pytest.fixture()
def fake_get(db_path, monkeypatch):
    """Replace httpx.Client.get with a scripted responder; records calls."""
    calls = []

    def install(responder):
        def fake_get(self, url, params=None, **kwargs):
            calls.append({"url": url, "params": params, "timeout": kwargs.get("timeout")})
            return responder(url, params, len(calls))

        monkeypatch.setattr(httpx.Client, "get", fake_get)
        return calls

    return install


def test_parses_results_into_articles(db_path, fake_get):
    calls = fake_get(
        lambda url, params, n: FakeResponse(
            200,
            {
                "results": [
                    make_result("Big News", "https://news.example.com/a", "body text",
                                "2026-12-05T08:00:00"),
                    make_result("Other", "https://blog.example.org/b"),
                ]
            },
        )
    )

    articles = search_news("test query", max_results=10)

    assert isinstance(articles[0], Article)
    assert articles[0].title == "Big News"
    assert articles[0].url == "https://news.example.com/a"
    assert articles[0].domain == "news.example.com"
    assert articles[0].content_snippet == "body text"
    assert articles[0].published_date == "2026-12-05T08:00:00"
    assert articles[1].published_date is None
    assert len(articles) == 2

    # Request shape: configured instance, /search, q + format=json + categories=news
    assert calls[0]["url"] == "http://localhost:8080/search"
    assert calls[0]["params"]["q"] == "test query"
    assert calls[0]["params"]["format"] == "json"
    assert calls[0]["params"]["categories"] == "news"
    assert calls[0]["timeout"] == 15.0


def test_respects_max_results(db_path, fake_get):
    results = [make_result(f"T{i}", f"https://s{i}.example.com/x") for i in range(30)]
    fake_get(lambda url, params, n: FakeResponse(200, {"results": results}))

    articles = search_news("q", max_results=5)
    assert len(articles) == 5


def test_excludes_sources_marked_excluded(db_path, fake_get):
    with db.get_connection() as conn:
        conn.execute("INSERT INTO sources (domain, excluded) VALUES ('blocked.example.com', 1)")
        conn.execute("INSERT INTO sources (domain, bias_json, excluded) "
                     "VALUES ('kept.example.com', '{}', 0)")
        conn.commit()

    fake_get(
        lambda url, params, n: FakeResponse(
            200,
            {
                "results": [
                    make_result("Blocked", "https://blocked.example.com/post"),
                    make_result("Kept", "https://kept.example.com/post"),
                ]
            },
        )
    )

    articles = search_news("q")
    assert [a.domain for a in articles] == ["kept.example.com"]


def test_retries_without_categories_on_4xx(db_path, fake_get):
    calls = fake_get(
        lambda url, params, n: FakeResponse(404)
        if params.get("categories") == "news"
        else FakeResponse(200, {"results": [make_result("Fallback", "https://f.example.com/")]})
    )

    articles = search_news("q")
    assert len(articles) == 1
    assert len(calls) == 2
    assert "categories" not in calls[1]["params"]


def test_retries_without_categories_on_empty_results(db_path, fake_get):
    calls = fake_get(
        lambda url, params, n: FakeResponse(200, {"results": []})
        if params.get("categories") == "news"
        else FakeResponse(200, {"results": [make_result("Fallback", "https://f.example.com/")]})
    )

    articles = search_news("q")
    assert len(articles) == 1
    assert len(calls) == 2


def test_connection_error_raises_searxng_error(db_path, fake_get):
    def boom(url, params, n):
        raise httpx.ConnectError("refused")

    fake_get(boom)
    with pytest.raises(SearXNGError):
        search_news("q")


def test_http_error_status_raises_searxng_error(db_path, fake_get):
    # 5xx is not retried; it must surface as SearXNGError.
    fake_get(lambda url, params, n: FakeResponse(500))
    with pytest.raises(SearXNGError):
        search_news("q")