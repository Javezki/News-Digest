"""Bounded researcher/critic agentic loop for digest generation.

Public API (used by T6/T7 consumers):
- run_agentic_loop(articles, topic, max_iterations=3) -> dict with keys:
    agreed_claims: list of {claim, sources, confidence}
    summary: str (generated from agreed_claims only; "" when none)
    rejected_claims: list of {claim, reason}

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

from app import llm_service

_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)
_DEFAULT_CONFIDENCE = 0.5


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
                    "confidence": item.get("confidence", _DEFAULT_CONFIDENCE),
                })
        return {"claims": claims, "summary": str(data.get("summary") or "")}
    # Fallback: treat the raw text as a single claim.
    raw = (text or "").strip()
    if not raw:
        return {"claims": [], "summary": ""}
    return {
        "claims": [{"claim": raw, "sources": [], "confidence": _DEFAULT_CONFIDENCE}],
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
            '"confidence": float}], "summary": str}.'
        )},
        {"role": "user", "content": (
            f"Topic: {topic}\nArticles:\n{listing}\n"
            f"Propose claims supported by these articles and a draft summary.{revision_note}"
        )},
    ]
    return _parse_research_response(llm_service.chat(messages))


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


def _summarize(articles: list, topic: str, agreed_claims: list) -> str:
    """Generate the final summary from agreed claims only."""
    listing = "\n".join(
        f"[{i}] {a.title} — {a.content_snippet}" for i, a in enumerate(articles)
    )
    claim_lines = "\n".join(f"- {c['claim']}" for c in agreed_claims)
    messages = [
        {"role": "system", "content": "You write concise, factual news digests."},
        {"role": "user", "content": (
            f"Topic: {topic}\nWrite a short digest based ONLY on these agreed claims:\n"
            f"{claim_lines}\n\nFor context, the source articles:\n{listing}"
        )},
    ]
    return (llm_service.chat(messages) or "").strip()


def run_agentic_loop(articles: list, topic: str, max_iterations: int = 3) -> dict:
    """Run the bounded researcher/critic loop and return the digest result.

    Returns {"agreed_claims": [...], "summary": str, "rejected_claims": [...]}.
    """
    result = {"agreed_claims": [], "summary": "", "rejected_claims": []}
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
                agreed.append(claim)
            elif verdict["verdict"] == "disagree":
                result["rejected_claims"].append(
                    {"claim": claim["claim"], "reason": verdict["reason"]}
                )
                feedback_parts.append(f"- \"{claim['claim']}\": {verdict['reason']}")
            # uncertain: conservatively excluded from both lists

        if agreed:
            result["agreed_claims"] = agreed
            result["summary"] = _summarize(articles, topic, agreed)
            return result

        # Nothing agreed: feed critic reasons back into the next research round.
        feedback = "\n".join(feedback_parts)

    return result