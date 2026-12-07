"""Tests for app.agentic_loop with llm_service.chat mocked.

Each test targets a specific failure mode of the researcher/critic loop:
agreement gating, disagreement rejection, multi-iteration revision,
max_iterations cap, JSON parse fallbacks, per-claim reasoning passthrough,
resolution of source indices into source objects with bias, and summary
citation markers bounded by the deduped top-level source list.
"""

import json

import pytest

from app import agentic_loop
from app.searxng_client import Article


def _article(title, domain="example.com"):
    return Article(
        title=title,
        url=f"https://{domain}/{title.replace(' ', '-')}",
        domain=domain,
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


def test_agreement_path(monkeypatch, db_path):
    """Critic agrees -> claim lands in agreed_claims with resolved sources; loop stops early."""
    chat = _ChatMock([
        _research_response([{"claim": "X happened", "sources": [0], "confidence": 0.9}]),
        _critic_response([{"claim_index": 0, "verdict": "agree", "reason": ""}]),
        "Final digest summary",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X")

    # Confidence is calibrated against the corroboration prior
    # (1 source, 1 domain): 0.4 * 0.9 + 0.6 * prior.
    expected_confidence = round(0.4 * 0.9 + 0.6 * (0.3 + 0.25 / 3 + 0.15 / 2), 2)
    assert result["agreed_claims"] == [
        {
            "claim": "X happened",
            "confidence": expected_confidence,
            "reasoning": "",
            "sources": [{
                "domain": "example.com",
                "url": "https://example.com/Alpha-story",
                "title": "Alpha story",
                "bias": agentic_loop.bias_service.get_bias("example.com"),
                "author": "",
                "author_notes": "",
            }],
        }
    ]
    assert result["rejected_claims"] == []
    assert result["summary"] == "Final digest summary"
    # Early stop: 1 research + 1 critic + 1 summary; no extra iterations.
    assert len(chat.calls) == 3


def test_reasoning_passthrough(monkeypatch, db_path):
    """Per-claim reasoning from the researcher is preserved on agreed claims."""
    chat = _ChatMock([
        _research_response([{
            "claim": "X happened", "sources": [0], "confidence": 0.85,
            "reasoning": "Two articles corroborate with details.",
        }]),
        _critic_response([{"claim_index": 0, "verdict": "agree", "reason": ""}]),
        "Summary",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X")

    assert result["agreed_claims"][0]["reasoning"] == "Two articles corroborate with details."


def test_source_resolution_carries_bias_and_skips_bad_indices(monkeypatch, db_path):
    """Source indices resolve to objects with bias; out-of-range indices are dropped."""
    articles = [_article("A", domain="reuters.com"), _article("B", domain="cnn.com")]
    chat = _ChatMock([
        _research_response([{"claim": "X", "sources": [0, 99, "bogus"], "confidence": 0.7}]),
        _critic_response([{"claim_index": 0, "verdict": "agree", "reason": ""}]),
        "Summary",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(articles, "topic X")

    sources = result["agreed_claims"][0]["sources"]
    assert len(sources) == 1
    assert sources[0]["domain"] == "reuters.com"
    assert sources[0]["title"] == "A"
    assert sources[0]["url"] == "https://reuters.com/A"
    assert sources[0]["bias"]["bias"] == "center"  # SEED_BIAS reuters.com


def test_source_resolution_carries_per_article_author_markers(monkeypatch, db_path):
    """Resolved sources take author/author_notes from the per-article
    authors_by_url mapping (keyed by article url); articles missing from the
    mapping degrade to empty strings, and no bias_json is consulted."""
    bias_service = agentic_loop.bias_service
    # Legacy cached author keys in bias_json must be ignored now.
    bias_service.ensure_source("reuters.com")
    from app.db import get_connection
    with get_connection() as conn:
        conn.execute(
            "UPDATE sources SET bias_json = ? WHERE domain = ?",
            (json.dumps({"bias": "center", "author": "Stale Cached",
                         "author_notes": "should not surface"}), "reuters.com"),
        )
        conn.commit()

    articles = [_article("A", domain="reuters.com"), _article("B", domain="example.com")]
    authors_by_url = {
        "https://reuters.com/A": {"author": "Jane Doe", "author_notes": "Veteran wire reporter."},
    }

    claim = {"claim": "X", "sources": [0, 1]}
    resolved = agentic_loop._resolve_sources(claim, articles, authors_by_url)

    reuters, example = resolved["sources"]
    assert (reuters["author"], reuters["author_notes"]) == ("Jane Doe", "Veteran wire reporter.")
    # Article B absent from the mapping -> empty strings.
    assert (example["author"], example["author_notes"]) == ("", "")


def test_source_resolution_without_author_mapping_yields_empty_strings(monkeypatch, db_path):
    """No authors_by_url (default None) -> author markers are empty strings."""
    articles = [_article("A", domain="reuters.com")]
    claim = {"claim": "X", "sources": [0]}
    resolved = agentic_loop._resolve_sources(claim, articles)
    assert (resolved["sources"][0]["author"], resolved["sources"][0]["author_notes"]) == ("", "")


def test_run_agentic_loop_passes_authors_by_url_to_resolved_sources(monkeypatch, db_path):
    """End-to-end: authors_by_url supplied to run_agentic_loop surfaces on resolved sources."""
    articles = [_article("A", domain="reuters.com")]
    chat = _ChatMock([
        _research_response([{"claim": "X", "sources": [0], "confidence": 0.9}]),
        _critic_response([{"claim_index": 0, "verdict": "agree", "reason": ""}]),
        "Digest[1]",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(
        articles, "topic X",
        authors_by_url={"https://reuters.com/A": {"author": "Jane Doe",
                                                  "author_notes": "Veteran wire reporter."}},
    )

    source = result["agreed_claims"][0]["sources"][0]
    assert source["author"] == "Jane Doe"
    assert source["author_notes"] == "Veteran wire reporter."
    # Deduped top-level source list carries the same markers.
    assert result["sources"][0]["author"] == "Jane Doe"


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


def test_multi_iteration_revision(monkeypatch, db_path):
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


def test_research_prompt_requests_reasoning(monkeypatch):
    """The researcher system prompt must ask for per-claim reasoning."""
    chat = _ChatMock([
        _research_response([{"claim": "X", "sources": [], "confidence": 0.5}]),
        _critic_response([{"claim_index": 0, "verdict": "agree", "reason": ""}]),
        "Summary",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    agentic_loop.run_agentic_loop(ARTICLES, "topic X")

    assert "reasoning" in chat.calls[0][0]["content"]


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


def test_json_parse_fallback_raw_text(db_path, monkeypatch):
    """Non-JSON researcher response is treated as a single claim."""
    chat = _ChatMock([
        "The sky is green.",  # plain text, not JSON
        _critic_response([{"claim_index": 0, "verdict": "agree", "reason": ""}]),
        "Summary",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X")

    assert result["agreed_claims"] == [
        {"claim": "The sky is green.", "sources": [], "confidence": 0.38, "reasoning": ""}
    ]


def test_json_parse_fallback_regex_extraction(monkeypatch, db_path):
    """JSON embedded in surrounding prose is extracted via regex fallback."""
    prose = 'Sure! Here is the result: {"claims": [{"claim": "Embedded", "sources": [0], "confidence": 0.7}], "summary": "s"} Hope that helps.'
    chat = _ChatMock([
        prose,
        _critic_response([{"claim_index": 0, "verdict": "agree", "reason": ""}]),
        "Summary",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X")

    assert [c["claim"] for c in result["agreed_claims"]] == ["Embedded"]
    # Raw 0.7 calibrated against the 1-source/1-domain prior -> 0.55.
    assert result["agreed_claims"][0]["confidence"] == 0.55
    # The single source index was resolved into a source object.
    assert [s["domain"] for s in result["agreed_claims"][0]["sources"]] == ["example.com"]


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


def test_map_summary_citations_strips_out_of_range_keeps_valid():
    """In-range markers are kept (normalized); out-of-range markers are removed."""
    sources = [{"domain": "a.com"}, {"domain": "b.com"}]

    text = "Fact one[1] and fact two [2], bogus [0], phantom [3], and [ 1 ]."
    cleaned = agentic_loop._map_summary_citations(text, sources)

    assert cleaned == "Fact one[1] and fact two [2], bogus , phantom , and [1]."
    # Non-numeric brackets and markdown syntax are untouched.
    assert agentic_loop._map_summary_citations("**bold** [beta]", sources) == "**bold** [beta]"
    assert agentic_loop._map_summary_citations("", sources) == ""


def test_run_agentic_loop_summary_markers_bounded_by_deduped_sources(monkeypatch, db_path):
    """Summary markers are stripped to the deduped top-level source count."""
    claims = [
        {"claim": "First fact", "sources": [0, 1], "confidence": 0.9},
        {"claim": "Second fact", "sources": [0], "confidence": 0.8},
    ]
    chat = _ChatMock([
        _research_response(claims),
        _critic_response([
            {"claim_index": 0, "verdict": "agree", "reason": ""},
            {"claim_index": 1, "verdict": "agree", "reason": ""},
        ]),
        "# Digest\n\n**First** fact[1][2] and second[1][3] but also [5] and [0].",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X")

    # Deduped in claim order: article 0 domain first, article 1 domain second;
    # the second claim's duplicate domain is dropped.
    assert [s["domain"] for s in result["sources"]] == ["example.com"]
    assert len(result["sources"]) == 1
    assert result["summary"].count("[1]") == 2
    # Out-of-range markers ([2].. beyond 1 source, [0]) are stripped.
    assert "[2]" not in result["summary"]
    assert "[5]" not in result["summary"] and "[0]" not in result["summary"]


def test_run_agentic_loop_markers_use_deduped_source_order(monkeypatch, db_path):
    """Distinct domains across claims number the top-level list in claim order."""
    articles = [_article("A", domain="reuters.com"), _article("B", domain="cnn.com")]
    claims = [
        {"claim": "First", "sources": [0], "confidence": 0.9},
        {"claim": "Second", "sources": [0, 1], "confidence": 0.8},
        {"claim": "Third", "sources": [1], "confidence": 0.7},
    ]
    chat = _ChatMock([
        _research_response(claims),
        _critic_response([
            {"claim_index": 0, "verdict": "agree", "reason": ""},
            {"claim_index": 1, "verdict": "agree", "reason": ""},
            {"claim_index": 2, "verdict": "agree", "reason": ""},
        ]),
        "Digest[1][2]",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(articles, "topic X")

    assert [s["domain"] for s in result["sources"]] == ["reuters.com", "cnn.com"]
    assert result["summary"] == "Digest[1][2]"


def test_summarize_prompt_asks_for_source_numbers(monkeypatch, db_path):
    """The summary prompt provides a numbered source list and asks for [n] source markers."""
    chat = _ChatMock([
        _research_response([{"claim": "X", "sources": [0], "confidence": 0.5}]),
        _critic_response([{"claim_index": 0, "verdict": "agree", "reason": ""}]),
        "Digest[1]",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    agentic_loop.run_agentic_loop(ARTICLES, "topic X")

    system_prompt = chat.calls[2][0]["content"]
    user_prompt = chat.calls[2][1]["content"]
    # The numbered listing carries the deduped source's domain and url.
    assert "[1] example.com" in user_prompt
    assert "https://example.com/Alpha-story" in user_prompt
    # Prompt asks to cite source numbers after sentences/claims.
    assert "[n]" in system_prompt
    assert "[1][3]" in system_prompt
    assert "supporting source" in system_prompt


def test_confidence_clamped_to_unit_bounds(db_path, monkeypatch):
    """Out-of-range researcher confidence is clamped into [0, 1] and stays bounded."""
    chat = _ChatMock([
        _research_response([
            {"claim": "Too high", "sources": [0], "confidence": 5.0},
            {"claim": "Too low", "sources": [1], "confidence": -3.0},
        ]),
        _critic_response([
            {"claim_index": 0, "verdict": "agree", "reason": ""},
            {"claim_index": 1, "verdict": "agree", "reason": ""},
        ]),
        "Summary",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X")

    confidences = [c["confidence"] for c in result["agreed_claims"]]
    assert len(confidences) == 2
    assert all(isinstance(c, float) and 0.0 <= c <= 1.0 for c in confidences)
    # Clamped raw 5.0 stays well above clamped raw -3.0 (calibration is monotone
    # in the raw confidence), so ordering is preserved and bounds are enforced.
    assert confidences[0] > confidences[1]


def test_missing_and_invalid_confidence_default_to_half(db_path, monkeypatch):
    """Missing, non-numeric, or boolean confidences fall back to 0.5 before calibration.

    Catches regression where a bool/non-numeric confidence would slip through
    as truthy (True) or crash the calibration math.
    """
    claims = [
        {"claim": "No confidence key", "sources": [0]},
        {"claim": "String confidence", "sources": [1], "confidence": "high"},
        {"claim": "Boolean confidence", "sources": [0], "confidence": True},
    ]
    chat = _ChatMock([
        _research_response(claims),
        _critic_response([
            {"claim_index": 0, "verdict": "agree", "reason": ""},
            {"claim_index": 1, "verdict": "agree", "reason": ""},
            {"claim_index": 2, "verdict": "agree", "reason": ""},
        ]),
        "Summary",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(ARTICLES, "topic X")

    # Default 0.5 + same source structure -> identical calibrated confidence;
    # a leaked boolean would instead yield a distinctly different value.
    calibrated = [c["confidence"] for c in result["agreed_claims"]]
    assert len(set(calibrated)) == 1
    expected = round(0.4 * agentic_loop._DEFAULT_CONFIDENCE
                     + 0.6 * agentic_loop._corroboration_prior([{"domain": "example.com"}]), 2)
    assert calibrated == [expected, expected, expected]


def test_calibration_reflects_corroboration_count_and_domains(db_path, monkeypatch):
    """Calibration differs by corroborating source count and distinct domains.

    Same raw confidence: 0 sources < 2 sources/1 domain < 2 sources/2 domains;
    duplicate-domain articles earn source credit but no extra domain credit.
    """
    articles = [
        _article("A", domain="reuters.com"),
        _article("B", domain="reuters.com"),
        _article("C", domain="cnn.com"),
    ]
    claims = [
        {"claim": "Unsupported", "sources": [], "confidence": 0.8},
        {"claim": "Dual single-domain", "sources": [0, 1], "confidence": 0.8},
        {"claim": "Two domains", "sources": [0, 2], "confidence": 0.8},
    ]
    chat = _ChatMock([
        _research_response(claims),
        _critic_response([
            {"claim_index": 0, "verdict": "agree", "reason": ""},
            {"claim_index": 1, "verdict": "agree", "reason": ""},
            {"claim_index": 2, "verdict": "agree", "reason": ""},
        ]),
        "Summary",
    ])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop(articles, "topic X")

    unsupported, dual_same, two_domains = (c["confidence"] for c in result["agreed_claims"])
    assert unsupported < dual_same < two_domains
    # Deterministic given the same sources.
    assert unsupported == 0.5      # 0.4*0.8 + 0.6*0.3 prior (no corroboration)
    expected_dual = round(
        0.4 * 0.8 + 0.6 * agentic_loop._corroboration_prior(
            [{"domain": "reuters.com"}, {"domain": "reuters.com"}]), 2)
    expected_two = round(
        0.4 * 0.8 + 0.6 * agentic_loop._corroboration_prior(
            [{"domain": "reuters.com"}, {"domain": "cnn.com"}]), 2)
    assert dual_same == expected_dual
    assert result["agreed_claims"][0]["sources"] == []


def test_empty_articles_short_circuit(monkeypatch):
    """No articles -> empty result without any LLM call."""
    chat = _ChatMock([])
    monkeypatch.setattr(agentic_loop.llm_service, "chat", chat)

    result = agentic_loop.run_agentic_loop([], "topic X")

    assert result == {
        "agreed_claims": [], "summary": "", "rejected_claims": [], "sources": []
    }
    assert chat.calls == []