"""Tests for app.llm_service with the openai client mocked via monkeypatch."""

import math
import types

import pytest

from app import llm_service
from app.settings_service import set_setting


class _FakeCompletions:
    def __init__(self):
        self.response = None
        self.error = None
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        error = self.error
        if error is None:
            error = _FakeCompletions.default_error
        if error is not None:
            raise error
        # Fall back to class-level defaults so per-test instances
        # (created fresh inside production code) see configured values.
        return (
            self.response
            if self.response is not None
            else _FakeCompletions.default_response
        )


_FakeCompletions.default_error = None


class _FakeEmbeddings:
    def __init__(self):
        self.vectors = []
        self.error = None
        self.raw_response = None
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        error = self.error if self.error is not None else _FakeEmbeddings.default_error
        if error is not None:
            raise error
        # raw_response lets tests simulate servers that return a bare list
        # instead of the OpenAI {"data": [...]} envelope.
        raw = (
            self.raw_response
            if self.raw_response is not None
            else _FakeEmbeddings.default_raw_response
        )
        if raw is not None:
            return raw
        vectors = self.vectors if self.vectors else _FakeEmbeddings.default_vectors
        data = [types.SimpleNamespace(embedding=v) for v in vectors]
        return types.SimpleNamespace(data=data)


_FakeEmbeddings.default_vectors = []
_FakeEmbeddings.default_error = None
_FakeEmbeddings.default_raw_response = None


class _FakeOpenAI:
    """Stand-in for openai.OpenAI capturing construction kwargs."""

    instances = []

    def __init__(self, **kwargs):
        self.init_kwargs = kwargs
        self.chat = types.SimpleNamespace(completions=_FakeCompletions())
        self.embeddings = _FakeEmbeddings()
        _FakeOpenAI.instances.append(self)


@pytest.fixture()
def fake_openai(monkeypatch, db_path):
    _FakeOpenAI.instances.clear()
    _FakeCompletions.default_response = None
    _FakeCompletions.default_error = None
    _FakeEmbeddings.default_vectors = []
    _FakeEmbeddings.default_error = None
    _FakeEmbeddings.default_raw_response = None
    monkeypatch.setattr(llm_service, "OpenAI", _FakeOpenAI)
    set_setting("openai_api_key", "test-key")
    set_setting("openai_base_url", "")
    set_setting("chat_model", "chat-test")
    set_setting("embedding_model", "emb-test")
    return _FakeOpenAI


# --- chat ---


def test_chat_returns_content_and_uses_settings(fake_openai):
    _FakeCompletions.default_response = types.SimpleNamespace(
        choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="hi"))]
    )
    result = llm_service.chat([{"role": "user", "content": "hello"}])
    assert result == "hi"
    client = fake_openai.instances[-1]
    assert client.init_kwargs["api_key"] == "test-key"
    assert "base_url" not in client.init_kwargs  # empty base_url must be omitted
    call = client.chat.completions.calls[0]
    assert call["model"] == "chat-test"
    assert call["temperature"] == 0.3


def test_chat_passes_base_url_when_configured(fake_openai, db_path):
    set_setting("openai_base_url", "http://localhost:9999/v1")
    _FakeCompletions.default_response = types.SimpleNamespace(
        choices=[types.SimpleNamespace(message=types.SimpleNamespace(content="ok"))]
    )
    llm_service.chat([{"role": "user", "content": "x"}])
    assert fake_openai.instances[-1].init_kwargs["base_url"] == "http://localhost:9999/v1"


def test_chat_raises_llm_error_on_api_failure(fake_openai):
    _FakeCompletions.default_error = RuntimeError("boom")
    with pytest.raises(llm_service.LLMError) as exc_info:
        llm_service.chat([{"role": "user", "content": "x"}])
    assert "boom" in str(exc_info.value)


# --- embed ---


def test_embed_returns_vectors_and_uses_model(fake_openai):
    set_setting("embedding_model", "emb-test")
    _FakeEmbeddings.default_vectors = [[0.1, 0.2], [0.3, 0.4]]
    result = llm_service.embed(["a", "b"])
    assert result == [[0.1, 0.2], [0.3, 0.4]]
    call = fake_openai.instances[-1].embeddings.calls[0]
    assert call["model"] == "emb-test"
    assert call["input"] == ["a", "b"]


def test_embed_handles_bare_list_of_dicts(fake_openai):
    # Regression: server returns [{"embedding": [...], "index": 0}, ...]
    # instead of the OpenAI envelope; old code raised AttributeError on .data.
    _FakeEmbeddings.default_raw_response = [
        {"embedding": [0.1, 0.2], "index": 0},
        {"embedding": [0.3, 0.4], "index": 1},
    ]
    result = llm_service.embed(["a", "b"])
    assert result == [[0.1, 0.2], [0.3, 0.4]]


def test_embed_handles_bare_list_of_lists(fake_openai):
    # Regression: server returns [[...], [...]] with no wrapper at all.
    _FakeEmbeddings.default_raw_response = [[1.0, 2.0], [3.0, 4.0]]
    result = llm_service.embed(["a", "b"])
    assert result == [[1.0, 2], [3.0, 4]]


def test_embed_passes_encoding_format_float(fake_openai):
    # Regression: openai SDK 3.65.0 attaches a post_parser that crashes with
    # AttributeError ('list' object has no attribute 'data') on bare-list
    # responses unless encoding_format is supplied.
    _FakeEmbeddings.default_raw_response = [[1.0, 2.0], [3.0, 4.0]]
    result = llm_service.embed(["a", "b"])
    call = fake_openai.instances[-1].embeddings.calls[0]
    assert call["encoding_format"] == "float"
    assert result == [[1.0, 2], [3.0, 4]]


def test_embed_unwraps_doubly_nested_envelope(fake_openai):
    # Regression: server returns {"data": [{"embedding": [[...]]}]} — the
    # embedding value is a list containing one vector; old code kept the
    # nested list and cosine_similarity later raised
    # TypeError: can't multiply sequence by non-int of type 'list'.
    _FakeEmbeddings.default_raw_response = {
        "data": [
            {"embedding": [[0.1, 0.2]], "index": 0},
            {"embedding": [[0.3, 0.4]], "index": 1},
        ]
    }
    result = llm_service.embed(["a", "b"])
    assert result == [[0.1, 0.2], [0.3, 0.4]]


def test_embed_unwraps_doubly_nested_bare_list(fake_openai):
    # Regression: server returns a bare [[[...], [...]]] with no envelope.
    _FakeEmbeddings.default_raw_response = [[[1.0, 2.0]], [[3.0, 4.0]]]
    result = llm_service.embed(["a", "b"])
    assert result == [[1.0, 2.0], [3.0, 4.0]]


def test_embed_unwraps_nested_sdk_object(fake_openai):
    # SDK-style objects whose .embedding is itself a nested list.
    _FakeEmbeddings.default_raw_response = types.SimpleNamespace(
        data=[
            types.SimpleNamespace(embedding=[[0.5, 0.6]]),
            types.SimpleNamespace(embedding=[[0.7, 0.8]]),
        ]
    )
    result = llm_service.embed(["a", "b"])
    assert result == [[0.5, 0.6], [0.7, 0.8]]


def test_embed_raises_llm_error_when_vector_not_flat(fake_openai):
    # Regression: server returns vectors containing nested lists that the
    # unwrap logic can't flatten (e.g. [[1.0, [2.0, 3.0]]]); old code passed
    # the malformed vector through and cosine_similarity later crashed with
    # TypeError: can't multiply sequence by non-int of type 'list'.
    # The shape [[1.0, [...]]] is ambiguous with a wrapped 1-D vector, so
    # embed() must validate element types and reject it rather than return
    # non-numeric vectors.
    _FakeEmbeddings.default_raw_response = {
        "data": [
            {"embedding": [1.0, [2.0, 3.0]]},
        ]
    }
    with pytest.raises(llm_service.LLMError) as exc_info:
        llm_service.embed(["a"])
    assert "not a flat list of numbers" in str(exc_info.value)


def test_embed_batch_of_flat_vectors_is_not_unwrapped(fake_openai):
    # The whole response being a bare list of flat vectors must be treated
    # as the vectors, not unwrapped as if it were one doubly-nested vector.
    _FakeEmbeddings.default_raw_response = [[1.0, 0.0], [0.0, 1.0]]
    assert llm_service.embed(["a", "b"]) == [[1.0, 0], [0, 1]]


def test_embed_rejects_non_numeric_in_batch(fake_openai):
    # A batch response where one vector contains nested lists must be
    # rejected rather than passed through.
    _FakeEmbeddings.default_raw_response = {
        "data": [
            {"embedding": [[1.0, 2.0]]},
            {"embedding": [3.0, [4.0, 5.0]]},
        ]
    }
    with pytest.raises(llm_service.LLMError):
        llm_service.embed(["a", "b"])


def test_embed_raises_llm_error_when_vector_has_non_numeric_elements(fake_openai):
    _FakeEmbeddings.default_raw_response = {
        "data": [
            {"embedding": ["0.1", "0.2"]},
        ]
    }
    with pytest.raises(llm_service.LLMError):
        llm_service.embed(["a"])


def test_cosine_similarity_rejects_non_numeric_vectors():
    # Defensive check: cosine_similarity must fail fast with LLMError
    # instead of TypeError when given vectors with list elements.
    with pytest.raises(llm_service.LLMError):
        llm_service.cosine_similarity([1.0, [2.0]], [1.0, 1])
    with pytest.raises(llm_service.LLMError):
        llm_service.cosine_similarity("not-a-vector", [1.0, 2.0])


def test_embed_raises_llm_error_on_api_failure(fake_openai):
    _FakeEmbeddings.default_error = RuntimeError("emb boom")
    with pytest.raises(llm_service.LLMError) as exc_info:
        llm_service.embed(["a"])
    assert "emb boom" in str(exc_info.value)


# --- dedupe_and_rank ---


class _Article:
    def __init__(self, title, snippet):
        self.title = title
        self.content_snippet = snippet


def _fake_embedder(vectors_by_text):
    """Return a replacement embed() that maps text -> vector."""

    def embed(texts):
        return [vectors_by_text[t] for t in texts]

    return embed


def test_dedupe_and_rank_removes_duplicates_and_ranks(monkeypatch):
    query = "AI chips"
    a1 = _Article("AI chip news", "semiconductor")
    a1_dup = _Article("AI chip news", "semiconductor")  # near-duplicate of a1
    b = _Article(" unrelated", "garden plants")
    c = _Article("AI chip roundup", "more chips")

    vectors = {
        "AI chips": [1.0, 0.0],
        "AI chip news semiconductor": [0.99, 0.1],   # sim ~0.995 with query
        " unrelated garden plants": [0.0, 1.0],      # sim 0 with query
        "AI chip roundup more chips": [0.7, 0.7],    # sim ~0.707 with query
    }
    monkeypatch.setattr(llm_service, "embed", _fake_embedder(vectors))

    result = llm_service.dedupe_and_rank([a1, a1_dup, b, c], query)
    # a1_dup dropped (near-duplicate of a1); b ranked below c; a1 first.
    assert result == [a1, c, b]


def test_dedupe_and_rank_respects_max_keep(monkeypatch):
    query = "q"
    arts = [_Article(f"t{i}", "s") for i in range(5)]
    vectors = {"q": [1.0, 0.0]}
    # Each article gets a distinct similarity to the query, all above dup threshold vs each other.
    sims = [0.9, 0.8, 0.7, 0.6, 0.5]
    for i, s in enumerate(sims):
        vectors[f"t{i} s"] = [s, math.sqrt(1 - s * s)]
    monkeypatch.setattr(llm_service, "embed", _fake_embedder(vectors))

    result = llm_service.dedupe_and_rank(arts, query, max_keep=2)
    assert len(result) == 2
    assert result[0] is arts[0]  # highest similarity first


def test_dedupe_and_rank_with_doubly_nested_embeddings(fake_openai):
    # End-to-end regression: doubly-nested server response must still let
    # dedupe_and_rank run (cosine_similarity receives flat vectors).
    _FakeEmbeddings.default_raw_response = {
        "data": [
            {"embedding": [[1.0, 0.0]]},  # query
            {"embedding": [[0.99, 0.1]]},
            {"embedding": [[0.99, 0.2]]},  # near-duplicate of previous
            {"embedding": [[0.0, 1.0]]},
        ]
    }
    a1 = _Article("AI chip news", "semiconductor")
    a1_dup = _Article("AI chip news", "semiconductor")
    b = _Article(" unrelated", "garden plants")
    result = llm_service.dedupe_and_rank([a1, a1_dup, b], "AI chips")
    # a1 and a1_dup have identical vectors, so a1_dup is dropped as a
    # near-duplicate; b is kept and ranked below a1.
    assert result == [a1, b]
    assert result[0] is a1
    assert result[1] is b


def test_dedupe_and_rank_empty_articles(monkeypatch):
    monkeypatch.setattr(llm_service, "embed", _fake_embedder({"q": [1.0]}))
    assert llm_service.dedupe_and_rank([], "q") == []