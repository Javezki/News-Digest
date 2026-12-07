"""Tests for the digest markdown renderer and the content_html API field."""

import json

from app import markdown_render

SOURCES = [
    {
        "domain": "reuters.com",
        "url": "https://reuters.com/a",
        "title": "Bill passes",
        "author": "A. Reporter",
        "bias": {"bias": "center", "media_bias_factuality_rating": "high"},
    },
    {
        "domain": "cnn.com",
        "url": "https://cnn.com/b",
        "title": "Analysis & notes",
        "bias": {"bias": "left", "media_bias_factuality_rating": "mixed"},
    },
]


def test_headings_bold_and_lists_render():
    md = "## Header\n\nSome **bold** text.\n\n- one\n- two"
    html = markdown_render.render_summary_html(md, SOURCES)
    assert "<h2>Header</h2>" in html
    assert "<strong>bold</strong>" in html
    assert "<ul><li>one</li><li>two</li></ul>" in html


def test_citation_marker_becomes_hoverable_sup_with_source_data():
    html = markdown_render.render_summary_html("A claim [1].", SOURCES)
    assert '<sup class="citation" tabindex="0" data-cite="1"' in html
    assert 'data-domain="reuters.com"' in html
    assert 'data-title="Bill passes"' in html
    assert 'data-bias="center"' in html
    assert 'data-factuality="high"' in html
    assert 'data-url="https://reuters.com/a"' in html
    assert 'data-author="A. Reporter"' in html
    # Native title tooltips are removed (only data-title remains); the SPA
    # draws its own pointer-positioned teaser.
    import re as _re

    assert not _re.search(r'(?<!data-)title=', html)
    assert ">[1]</sup>" in html


def test_out_of_range_and_non_numeric_markers_stripped():
    html = markdown_render.render_summary_html("X [3][99] end.", SOURCES)
    assert "citation" not in html
    assert "[3]" not in html  # out-of-range numeric markers stripped
    assert "[99]" not in html
    assert "X" in html and "end." in html

    # Non-numeric bracketed text (e.g. [beta]) is left untouched.
    html2 = markdown_render.render_summary_html("See [beta] now.", SOURCES)
    assert "[beta]" in html2


def test_article_content_is_html_escaped():
    html = markdown_render.render_summary_html(
        "<script>alert('xss')</script> & stuff", SOURCES
    )
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    # Attributes built from source data must also be escaped.
    evil = [dict(SOURCES[0], title='<img src=x onerror=alert(1)>')]
    html2 = markdown_render.render_summary_html("t [1]", evil)
    assert "<img" not in html2
    assert "data-title=\"&lt;img" in html2


def test_api_summary_exposes_content_html(db_path):
    from fastapi.testclient import TestClient

    from app.db import get_connection
    from app.main import create_app
    from app import prompts

    p = prompts.create_prompt("climate", "09:00")
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO summaries (prompt_id, content, sources_json) "
            "VALUES (?, '## News [1] and more [2]', ?)",
            (p.id, json.dumps(SOURCES)),
        )
        conn.commit()
        sid = cur.lastrowid

    with TestClient(create_app()) as client:
        body = client.get(f"/api/summaries/{sid}").json()
        assert body["content"] == "## News [1] and more [2]"
        html = body["content_html"]
        assert "<h2>" in html
        assert 'data-cite="1"' in html
        assert 'data-domain="reuters.com"' in html
        assert 'data-cite="2"' in html
        # Stored markdown content stays intact for backward compatibility.
        row = conn.execute(
            "SELECT content FROM summaries WHERE id = ?", (sid,)
        ).fetchone()
        assert row["content"] == "## News [1] and more [2]"