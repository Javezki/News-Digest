"""OpenAI-compatible LLM service: chat, embeddings, and dedupe/ranking.

Public API (used by T5 agentic loop and T6 consumers):
- LLMError: raised on any API failure with a clear message.
- chat(messages, temperature=0.3) -> str
- embed(texts) -> list[list[float]]
- dedupe_and_rank(articles, query, threshold=0.85, max_keep=12) -> list
- cosine_similarity(a, b) -> float

Articles are duck-typed: any object with .title and .content_snippet.
"""

import math

from openai import OpenAI

from app.settings_service import get_setting


class LLMError(Exception):
    """Raised when an LLM/embedding API call fails."""


def _client_kwargs() -> dict:
    kwargs = {"api_key": get_setting("openai_api_key")}
    base_url = get_setting("openai_base_url")
    if base_url:
        kwargs["base_url"] = base_url
    return kwargs


def chat(messages: list, temperature: float = 0.3) -> str:
    """Send a chat completion request and return the assistant message text."""
    try:
        client = OpenAI(**_client_kwargs())
        response = client.chat.completions.create(
            model=get_setting("chat_model"),
            messages=messages,
            temperature=temperature,
        )
    except Exception as exc:
        raise LLMError(f"Chat completion failed: {exc}") from exc
    return response.choices[0].message.content


def _is_number(x) -> bool:
    return isinstance(x, (int, float))

def _is_flat_numeric_vector(vector) -> bool:
    """True when vector is a list whose elements are all numbers."""
    return isinstance(vector, list) and all(
        _is_number(x) and not isinstance(x, bool) for x in vector
    )


def _validate_vector(vector, index: int) -> list:
    """Ensure vector is a list of flat lists of numbers; raise LLMError otherwise.

    Accepts both a single flat vector and a batch wrapper like [[...], [...]]
    (e.g. a bare-list server response with no envelope).
    """
    def _bad():
        raise LLMError(
            f"Embedding response malformed: embedding #{index} is not a flat "
            f"list of numbers (got {type(vector).__name__} with "
            f"element types {[type(x).__name__ for x in vector] if isinstance(vector, list) else 'n/a'})"
        )

    if not isinstance(vector, list):
        _bad()
    if _is_flat_numeric_vector(vector):
        return vector
    # Batch-wrapper shape: every element must itself be a flat numeric vector.
    if vector and all(_is_flat_numeric_vector(v) for v in vector):
        return vector
    _bad()


def embed(texts: list) -> list:
    """Return one embedding vector per input text, in order."""
    try:
        client = OpenAI(**_client_kwargs())
        response = client.embeddings.create(
            model=get_setting("embedding_model"),
            input=texts,
            # encoding_format makes the SDK skip its post_parser, which
            # crashes on servers that return a bare JSON list instead of
            # the {"object": "list", "data": [...]} envelope.
            encoding_format="float",
        )
    except Exception as exc:
        raise LLMError(f"Embedding request failed: {exc}") from exc
    # Some OpenAI-compatible servers return a bare JSON list of embeddings
    # instead of the {"object": "list", "data": [...]} envelope, so the SDK
    # hands back a plain list with no .data attribute.
    if isinstance(response, dict):
        items = response["data"]
    elif isinstance(response, list):
        items = response
    else:
        items = response.data
    # If the whole response is a non-empty bare list of flat numeric vectors
    # (no envelope), treat it as the vectors themselves. A single-item list
    # is ambiguous with one doubly-nested vector {"embedding": [[...]]} and
    # is handled by the unwrap logic below.
    if (
        isinstance(items, list)
        and len(items) > 1
        and all(_is_flat_numeric_vector(v) for v in items)
    ):
        return [_validate_vector(v, i) for i, v in enumerate(items)]
    vectors = []
    for item in items:
        if isinstance(item, dict):
            vector = item["embedding"]
        elif isinstance(item, list):
            vector = item  # bare [[...]] response: item is the vector
        else:
            vector = item.embedding  # SDK Embedding objects
        # Some servers return a doubly-nested vector, e.g. {"embedding": [[...]]}
        # or a bare [[[...]]]; unwrap so each vector is flat. Only unwrap when
        # the outer list looks like a 1-element wrapper around a flat numeric
        # vector, so a 1-D value whose first element happens to be a list
        # (e.g. [[1.0, [2.0, 3.0]]]) is left alone and caught by validation.
        while (
            len(vector) == 1
            and isinstance(vector[0], list)
            and _is_flat_numeric_vector(vector[0])
        ):
            vector = vector[0]
        vectors.append(_validate_vector(vector, len(vectors)))
    return vectors


def cosine_similarity(a: list, b: list) -> float:
    """Pure-python cosine similarity; 0.0 when either vector has zero norm."""
    if not _is_flat_numeric_vector(a) or not _is_flat_numeric_vector(b):
        raise LLMError(
            "cosine_similarity received non-numeric vectors: "
            f"a={type(a).__name__}, b={type(b).__name__}; "
            "vectors must be flat lists of numbers"
        )
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def dedupe_and_rank(articles: list, query: str, threshold: float = 0.85, max_keep: int = 12) -> list:
    """Drop near-duplicate articles and rank the rest by similarity to query.

    Articles are duck-typed objects with .title and .content_snippet.
    Near-duplicates (cosine similarity >= threshold) keep the first occurrence.
    Returns at most max_keep articles ordered by descending query similarity.
    """
    if not articles:
        return []
    texts = [f"{a.title} {a.content_snippet}" for a in articles]
    vectors = embed([query] + texts)
    query_vec = vectors[0]
    article_vectors = vectors[1:]

    kept = []  # list of (article, similarity, vector)
    for article, vec in zip(articles, article_vectors):
        if any(cosine_similarity(vec, kept_vec) >= threshold for _, _, kept_vec in kept):
            continue
        kept.append((article, cosine_similarity(query_vec, vec), vec))

    kept.sort(key=lambda item: item[1], reverse=True)
    return [article for article, _, _ in kept[:max_keep]]
