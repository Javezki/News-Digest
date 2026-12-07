"""Bounded researcher/critic agentic loop for digest generation.

Public API (used by pipeline/scheduler consumers):
- run_agentic_loop(articles:, topic:, max_iterations=3,
                   authors_by_url=None) -> dict with keys:
    agreed_claims: list of {claim, confidence, reasoning,
                            sources: [{domain, url, title, bias}]}
    summary: str (generated from agreed_claims only; "" when none)
    rejected_claims: list of {claim, reason}
    sources: deduplicated top-level source list in claim order
             (first occurrence per domain wins)

Source indices the researcher cites are resolved against the article list
into source objects carrying the outlet's bias assessment so persisted
claims are self-contained for the UI, then calibrates each agreed claim's
confidence: values are validated to floats in [0,1] (clamped; missing or
non-numeric -> _DEFAULT_CONFIDENCE) and blended with a deterministic
corroboration prior derived from the resolved source count and distinct
source domains (see _calibrate_claim / _corroboration_prior). Summary
citation markers [n] refer to the 1-based position of the source in the
returned `sources` list, matching the frontend's resolution semantics.

Flow per iteration: the researcher proposes claims + a draft summary from
the articles; the critic tries to disprove each claim and returns
agree/disagree/uncertain verdicts. Only "agree" claims are accepted;
"disagree" claims are rejected with the critic's reason; "uncertain"
claims are conservatively dropped. The loop stops early when all claims
are agreed or after max_iterations rounds. All LLM traffic goes through
app.llm_service.chat().
"""

import json
import re

from app import bias_service, llm_service

_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)
_DEFAULT_CONFIDENCE = 0.5

# Structural calibration constants: blend the researcher's raw confidence with
# a corroboration-derived prior (more resolved sources and distinct outlet
# domains -> higher prior). Calibrated so 2 sources from 2 distinct domains
# lands in the frontend's "moderate" bucket (45-74%), matching how the
# researcher prompt justifies confidence ("number of corroborating outlets").
_CORROBORATION_PRIOR_WEIGHT = 0.6  # weight of the structural prior vs raw confidence
_PRIOR_BASE = 0.3                  # prior with no resolved corroborating sources
_MAX_SOURCE_CREDIT = 0.25          # max credit from resolved source count (capped at 3)
_MAX_DOMAIN_CREDIT = 0.15          # max credit from distinct domains (capped at 2)


def _valid_confidence(value):
    """Return `value` as a float clamped to [0, 1]; invalid/missing -> default.

    bools are rejected (isinstance(True, int) is True in Python) so a
    `true`/`false` confidence cannot masquerade as 1.0/0.0.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return _DEFAULT_CONFIDENCE
    return max(0.0, min(1.0, float(value)))


def _corroboration_prior(sources: list) -> float:
    """Deterministic structural prior in [_PRIOR_BASE, 1.0] from resolved sources.

    Reflects the researcher prompt's stated basis for confidence (number of
    corroborating outlets): credit grows with the resolved source count (capped
    at 3) and distinct source domains (capped at 2), in the order sources were
    resolved. Same sources -> same prior.
    """
    domains = set()
    for src in sources:
        domain = src.get("domain")
        if domain:
            domains.add(domain)
    source_credit = _MAX_SOURCE_CREDIT * min(len(sources), 3) / 3
    domain_credit = _MAX_DOMAIN_CREDIT * min(len(domains), 2) / 2
    return min(1.0, _PRIOR_BASE + source_credit + domain_credit)


def _calibrate_claim(claim: dict) -> dict:
    """Blend raw researcher confidence with the corroboration prior, in [0,1].

    Adjustments are bounded (at most +/-0.20): calibration nudges the
    researcher's number toward what the corroborating structure supports but
    never rewrites it, keeping confidence floats compatible with the frontend
    bucketing (low <45% / moderate 45-74% / high >=75%).
    """
    raw = _valid_confidence(claim.get("confidence"))
    prior = _corroboration_prior(claim.get("sources") or [])
    calibrated = ((1 - _CORROBORATION_PRIOR_WEIGHT) * raw
                  + _CORROBORATION_PRIOR_WEIGHT * prior)
    claim["confidence"] = max(0.0, min(1.0, round(calibrated, 2)))
    return claim


def _extract_json(text: str):
    """Parse JSON from an LLM response: direct loads, then regex block, else None."""
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        pass
    match = _JSON_BLOCK_RE.search(text or "")
    if match:
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            pass
    return None


def _parse_research_response(text: str) -> dict:
    """Return {"claims": [...], "summary": str}; fall back to raw text as one claim."""
    data = _extract_json(text)
    if isinstance(data, dict) and isinstance(data.get("claims"), list):
        claims = []
        for item in data["claims"]:
            if isinstance(item, dict) and item.get("claim"):
                claims.append({
                    "claim": str(item["claim"]),
                    "sources": item.get("sources") or [],
                    "confidence": _valid_confidence(item.get("confidence")),
                    "reasoning": str(item.get("reasoning") or ""),
                })
        return {"claims": claims, "summary": str(data.get("summary") or "")}
    # Fallback: treat the raw text as a single claim.
    raw = (text or "").strip()
    if not raw:
        return {"claims": [], "summary": ""}
    return {
        "claims": [
            {"claim": raw, "sources": [], "confidence": _DEFAULT_CONFIDENCE, "reasoning": ""}
        ],
        "summary": "",
    }


def _parse_critic_response(text: str, claim_count: int) -> list:
    """Return one verdict dict per claim; unparseable responses are all uncertain."""
    uncertain = {"verdict": "uncertain", "reason": "critic response could not be parsed"}
    data = _extract_json(text)
    verdicts = data.get("verdicts") if isinstance(data, dict) else None
    if not isinstance(verdicts, list):
        return [dict(uncertain) for _ in range(claim_count)]

    by_index = {}
    for item in verdicts:
        if isinstance(item, dict) and isinstance(item.get("claim_index"), int):
            by_index[item["claim_index"]] = item

    result = []
    for i in range(claim_count):
        item = by_index.get(i)
        if item is None:
            result.append(dict(uncertain))
            continue
        verdict = str(item.get("verdict", "uncertain")).lower()
        if verdict not in ("agree", "disagree", "uncertain"):
            verdict = "uncertain"
        result.append({"verdict": verdict, "reason": str(item.get("reason") or "")})
    return result


def _research(articles: list, topic: str, feedback: str = "") -> dict:
    """Ask the researcher for claims + draft summary, optionally revising per feedback."""
    listing = "\n".join(
        f"[{i}] {a.title} — {a.content_snippet}" for i, a in enumerate(articles)
    )
    revision_note = ""
    if feedback:
        revision_note = (
            "\nThe critic rejected or doubted your previous claims. Revise them "
            f"based on this feedback:\n{feedback}"
        )
    messages = [
        {"role": "system", "content": (
            "You are a careful news researcher. Respond ONLY with JSON of the form "
            '{"claims": [{"claim": str, "sources": [article indices], '
            '"confidence": float, "reasoning": str}], "summary": str}. '
            'Each "reasoning" is a 1-2 sentence explanation of why you assigned '
            'that confidence level (e.g. number of corroborating outlets, quality '
            'of evidence).'
        )},
        {"role": "user", "content": (
            f"Topic: {topic}\nArticles:\n{listing}\n"
            f"Propose claims supported by these articles and a draft summary.{revision_note}"
        )},
    ]
    return _parse_research_response(llm_service.chat(messages))


def _resolve_sources(claim: dict, articles: list, authors_by_url: dict = None) -> dict:
    """Replace a claim's article-index sources with resolved source objects.

    Out-of-range or non-integer indices are dropped; each resolved source
    carries domain, url, title, and the outlet's bias assessment (including
    any owner/funding markers). Author/author_notes come from the per-article
    `authors_by_url` mapping (keyed by article url) produced upstream;
    absent/failed lookups degrade to empty strings.
    """
    resolved = []
    for idx in claim.get("sources") or []:
        if not isinstance(idx, int) or not (0 <= idx < len(articles)):
            continue
        article = articles[idx]
        bias = bias_service.get_bias(article.domain)
        author_info = (authors_by_url or {}).get(article.url) or {}
        resolved.append({
            "domain": article.domain,
            "url": article.url,
            "title": article.title,
            "bias": bias,
            "author": author_info.get("author", ""),
            "author_notes": author_info.get("author_notes", ""),
        })
    claim["sources"] = resolved
    return claim


def _critique(articles: list, topic: str, claims: list) -> list:
    """Ask the critic to try to disprove each claim; returns per-claim verdicts."""
    listing = "\n".join(
        f"[{i}] {a.title} — {a.content_snippet}" for i, a in enumerate(articles)
    )
    claim_lines = "\n".join(
        f"{i}. {c['claim']} (sources: {c['sources']})" for i, c in enumerate(claims)
    )
    messages = [
        {"role": "system", "content": (
            "You are a skeptical fact-checker. Actively try to disprove each claim "
            "using only the articles. Respond ONLY with JSON of the form "
            '{"verdicts": [{"claim_index": int, "verdict": "agree"|"disagree"|"uncertain", '
            '"reason": str}]}.'
        )},
        {"role": "user", "content": (
            f"Topic: {topic}\nArticles:\n{listing}\nClaims to check:\n{claim_lines}"
        )},
    ]
    return _parse_critic_response(llm_service.chat(messages), len(claims))


def _build_sources_list(agreed_claims: list) -> list:
    """Deduplicate agreed claims' resolved sources into the top-level list.

    Walks the claims in order and appends each resolved source whose domain
    has not appeared yet (first occurrence wins), so the resulting list
    order defines the [n] numbering the summary citations use.
    """
    sources = []
    seen_domains = set()
    for claim in agreed_claims:
        for src in claim.get("sources") or []:
            domain = src.get("domain")
            if domain in seen_domains:
                continue
            seen_domains.add(domain)
            sources.append(src)
    return sources


def _summarize(articles: list, topic: str, agreed_claims: list, sources_list: list) -> str:
    """Generate the final summary from agreed claims only.

    The digest may use markdown formatting, and each sentence must cite the
    supporting sources with bracketed numbers [n] matching the 1-based
    position of the source in sources_list (not the claim position).
    """
    source_lines = "\n".join(
        f"[{i}] {s.get('domain')} — {s.get('url')} ({s.get('title') or 'untitled'})"
        for i, s in enumerate(sources_list, start=1)
    )
    claim_lines = "\n".join(
        f"- {c['claim']}" for c in agreed_claims
    )
    messages = [
        {"role": "system", "content": (
            "You write concise, factual news digests in markdown. You may use "
            "markdown formatting (headings, bold, bullets). Cite sources with "
            "bracketed numbers: after each sentence or claim, add a marker like "
            "[n] for every supporting source, where n is the 1-based number of "
            "that source in the provided numbered source list — e.g. "
            "\"…the bill passed [1][3].\" You must never invent source numbers "
            "outside the provided list."
        )},
        {"role": "user", "content": (
            f"Topic: {topic}\nWrite a short markdown-formatted digest based ONLY "
            f"on these agreed claims:\n"
            f"{claim_lines}\n\nNumbered sources (cite with [n], e.g. [1][3]):\n"
            f"{source_lines}\n\nAfter each sentence or claim, cite the numbers "
            f"of the supporting sources."
        )},
    ]
    return (llm_service.chat(messages) or "").strip()


_CITATION_MARKER_RE = re.compile(r"\[\s*(\d+)\s*\]")


def _map_summary_citations(summary_text: str, sources_list: list) -> str:
    """Strip citation markers [n] that are out of range of sources_list.

    Valid markers (1 <= n <= len(sources_list)) are normalized to [n]
    (e.g. "[ 1 ]" -> "[1]"); out-of-range markers are removed so the UI
    never sees dangling citations. Non-numeric bracketed text (e.g.
    [beta]) is left untouched.
    """
    def _replace(match):
        n = int(match.group(1))
        return f"[{n}]" if 1 <= n <= len(sources_list) else ""

    return _CITATION_MARKER_RE.sub(_replace, summary_text or "")


def run_agentic_loop(articles: list, topic: str, max_iterations: int = 3,
                     authors_by_url: dict = None) -> dict:
    """Run the bounded researcher/critic loop and return the digest result.

    `authors_by_url` optionally maps article url -> {"author": str,
    "author_notes": str} from per-article author assessment; resolved sources
    use it for their author markers (empty strings when absent).

    Returns {"agreed_claims": [...], "summary": str, "rejected_claims": [...],
             "sources": [...]}.
    """
    result = {"agreed_claims": [], "summary": "", "rejected_claims": [], "sources": []}
    if not articles:
        return result

    feedback = ""
    for _ in range(max(1, int(max_iterations))):
        research = _research(articles, topic, feedback)
        claims = research["claims"]
        if not claims:
            break

        verdicts = _critique(articles, topic, claims)
        agreed = []
        feedback_parts = []
        for claim, verdict in zip(claims, verdicts):
            if verdict["verdict"] == "agree":
                agreed.append(_calibrate_claim(
                    _resolve_sources(claim, articles, authors_by_url)))
            elif verdict["verdict"] == "disagree":
                result["rejected_claims"].append(
                    {"claim": claim["claim"], "reason": verdict["reason"]}
                )
                feedback_parts.append(f"- \"{claim['claim']}\": {verdict['reason']}")
            # uncertain: conservatively excluded from both lists

        if agreed:
            result["agreed_claims"] = agreed
            sources_list = _build_sources_list(agreed)
            result["sources"] = sources_list
            result["summary"] = _map_summary_citations(
                _summarize(articles, topic, agreed, sources_list), sources_list
            )
            return result

        # Nothing agreed: feed critic reasons back into the next research round.
        feedback = "\n".join(feedback_parts)

    return result