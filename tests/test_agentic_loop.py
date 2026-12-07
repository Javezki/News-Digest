"""Tests for app.agentic_loop with llm_service.chat mocked.

Each test targets a specific failure mode of the researcher/critic loop:
agreement gating, disagreement rejection, multi-iteration revision,
max_iterations cap, and JSON parse fallbacks.
"""

import json

import pytest

from app import agentic_loop
from app.searxng_client import Article


def _article(title):
    return Article(
        title=title,
        url=f"https://example.com/{title.replace(' ', '-')}",
        domain="example.com",
        content_snippet=f"snippet about {title}",
    )


ARTICLES = [_article("Alpha story"), _article("Beta story")]


class _ChatMock:
    """Queue of canned responses; records every chat() call."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, messages, temperature=0.3):
        self.calls.append(messages)
        assert self.responses, "unexpected extra chat() call"
        return self.responses.pop(0)


def _research_response(claims, summary="draft summary"):
    return json.dumps({"claims": claims, "summary": summary})


def _critic_response(verdicts):
    return json.dumps({"verdicts": verdicts})


def test_agreement_path(monkeypatch):
    """Critic agrees -> claim lands in agreed_claims; loop stops early (3 calls, not 7)."""
    chat = _ChatMock([
        _research_response([{"claim": "X happened", "sources": [0], "confidence": 0.9}]),
        _critic_response([{"claim_index": 0, "verdict": "agree", "reason": ""}]),
        "Final digest summary",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X")

    assert result["agreed_claims"] == [
        {"claim": "X happened", "sources": [0], "confidence": 0.9}
    ]
    assert result["rejected_claims"] == []
    assert result["summary"] == "Final digest summary"
    # Early stop: 1 research + 1 critic + 1 summary; no extra iterations.
    assert len(chat.calls) == 3


def test_disagreement_path(monkeypatch):
    """Critic disagree -> claim goes to rejected_claims with the critic's reason, not agreed."""
    chat = _ChatMock([
        _research_response([{"claim": "X happened", "sources": [0], "confidence": 0.9}]),
        _critic_response([{"claim_index": 0, "verdict": "disagree", "reason": "contradicted by article 1"}]),
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X", max_iterations=1)

    assert result["agreed_claims"] == []
    assert result["rejected_claims"] == [
        {"claim": "X happened", "reason": "contradicted by article 1"}
    ]
    # No agreed claims -> no summary LLM call.
    assert result["summary"] == ""
    assert len(chat.calls) == 2


def test_uncertain_excluded_from_agreed(monkeypatch):
    """Uncertain verdicts are conservatively excluded from agreed_claims."""
    chat = _ChatMock([
        _research_response([{"claim": "Maybe true", "sources": [1], "confidence": 0.4}]),
        _critic_response([{"claim_index": 0, "verdict": "uncertain", "reason": "weak evidence"}]),
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X", max_iterations=1)

    assert result["agreed_claims"] == []
    assert result["rejected_claims"] == []


def test_multi_iteration_revision(monkeypatch):
    """Round 1 rejected -> researcher revises -> round 2 agreed; feedback reaches round 2."""
    chat = _ChatMock([
        _research_response([{"claim": "Bad claim", "sources": [0], "confidence": 0.5}]),
        _critic_response([{"claim_index": 0, "verdict": "disagree", "reason": "no support"}]),
        _research_response([{"claim": "Revised claim", "sources": [1], "confidence": 0.8}]),
        _critic_response([{"claim_index": 0, "verdict": "agree", "reason": ""}]),
        "Digest of revised claim",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X", max_iterations=3)

    assert [c["claim"] for c in result["agreed_claims"]] == ["Revised claim"]
    assert result["rejected_claims"] == [{"claim": "Bad claim", "reason": "no support"}]
    assert result["summary"] == "Digest of revised claim"
    # 2 research + 2 critic + 1 summary; stopped early after agreement.
    assert len(chat.calls) == 5
    # Round-2 researcher prompt must carry the critic feedback.
    assert "no support" in chat.calls[2][1]["content"]


def test_max_iterations_cap(monkeypatch):
    """Critic never agrees -> exactly max_iterations rounds run, then stop."""
    chat = _ChatMock([
        _research_response([{"claim": "A", "sources": [], "confidence": 0.5}]),
        _critic_response([{"claim_index": 0, "verdict": "disagree", "reason": "r1"}]),
        _research_response([{"claim": "A again", "sources": [], "confidence": 0.5}]),
        _critic_response([{"claim_index": 0, "verdict": "disagree", "reason": "r2"}]),
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X", max_iterations=2)

    assert result["agreed_claims"] == []
    assert [r["reason"] for r in result["rejected_claims"]] == ["r1", "r2"]
    assert len(chat.calls) == 4  # no summary call without agreed claims


def test_json_parse_fallback_raw_text(monkeypatch):
    """Non-JSON researcher response is treated as a single claim."""
    chat = _ChatMock([
        "The sky is green.",  # plain text, not JSON
        _critic_response([{"claim_index": 0, "verdict": "agree", "reason": ""}]),
        "Summary",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X")

    assert result["agreed_claims"] == [
        {"claim": "The sky is green.", "sources": [], "confidence": 0.5}
    ]


def test_json_parse_fallback_regex_extraction(monkeypatch):
    """JSON embedded in surrounding prose is extracted via regex fallback."""
    prose = 'Sure! Here is the result: {"claims": [{"claim": "Embedded", "sources": [0], "confidence": 0.7}], "summary": "s"} Hope that helps.'
    chat = _ChatMock([
        prose,
        _critic_response([{"claim_index": 0, "verdict": "agree", "reason": ""}]),
        "Summary",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X")

    assert result["agreed_claims"] == [
        {"claim": "Embedded", "sources": [0], "confidence": 0.7}
    ]


def test_critic_unparseable_response_is_uncertain(monkeypatch):
    """Unparseable critic response yields uncertain verdicts (conservative exclusion)."""
    chat = _ChatMock([
        _research_response([{"claim": "C", "sources": [], "confidence": 0.5}]),
        "I think it's fine, probably.",  # not JSON
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X", max_iterations=1)

    assert result["agreed_claims"] == []
    assert result["rejected_claims"] == []


def test_empty_articles_short_circuit(monkeypatch):
    """No articles -> empty result without any LLM call."""
    chat = _ChatMock([])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop([], "topic X")

    assert result == {"agreed_claims": [], "summary": "", "rejected_claims": []}
    assert chat.calls == []