"""Settings service tests.

Failure modes covered:
- defaults returned for unset keys (catches missing default seeding).
- set/get persistence across connections (catches non-committed writes).
- unknown key handling (catches silent typos).
"""

import pytest

from app import settings_service


def test_defaults_for_unset_keys(db_path):
    assert settings_service.get_setting("searxng_url") == "http://localhost:8080"
    assert settings_service.get_setting("openai_api_key") == ""
    assert settings_service.get_setting("openai_base_url") == ""
    assert settings_service.get_setting("chat_model") == ""
    assert settings_service.get_setting("embedding_model") == ""


def test_set_then_get_persists_across_connections(db_path):
    settings_service.set_setting("searxng_url", "http://searx.example:8888")
    # Fresh connection: value must come from the DB, not in-memory state.
    assert settings_service.get_setting("searxng_url") == "http://searx.example:8888"


def test_set_overwrites_existing(db_path):
    settings_service.set_setting("chat_model", "gpt-old")
    settings_service.set_setting("chat_model", "gpt-new")
    assert settings_service.get_setting("chat_model") == "gpt-new"


def test_get_unknown_key_raises(db_path):
    with pytest.raises(KeyError):
        settings_service.get_setting("no_such_key")


def test_set_unknown_key_raises(db_path):
    with pytest.raises(KeyError):
        settings_service.set_setting("no_such_key", "v")


def test_search_aggressiveness_default_is_medium(db_path):
    # Catches missing default seeding for the new key.
    assert settings_service.get_setting("search_aggressiveness") == "medium"
    assert settings_service.get_all_settings()["search_aggressiveness"] == "medium"


def test_search_aggressiveness_set_then_get(db_path):
    settings_service.set_setting("search_aggressiveness", "high")
    assert settings_service.get_setting("search_aggressiveness") == "high"


def test_aggressiveness_caps_mapping(db_path):
    # Catches a wrong tuple in the level mapping (medium must equal the
    # pre-existing defaults 20/12/3).
    settings_service.set_setting("search_aggressiveness", "low")
    assert settings_service.aggressiveness_caps() == {
        "max_results": 10, "max_keep": 8, "max_iterations": 2,
    }
    settings_service.set_setting("search_aggressiveness", "high")
    assert settings_service.aggressiveness_caps()["max_results"] == 40
    settings_service.set_setting("search_aggressiveness", "medium")
    assert settings_service.aggressiveness_caps() == {
        "max_results": 20, "max_keep": 12, "max_iterations": 3,
    }


def test_aggressiveness_caps_unknown_value_falls_back_to_medium(db_path):
    # Unknown stored values must not crash the pipeline; they degrade to medium.
    settings_service.set_setting("search_aggressiveness", "banana")
    assert settings_service.aggressiveness_caps() == {
        "max_results": 20, "max_keep": 12, "max_iterations": 3,
    }


def test_get_all_settings_includes_defaults_and_overrides(db_path):
    settings_service.set_setting("chat_model", "m1")
    all_settings = settings_service.get_all_settings()
    assert all_settings["chat_model"] == "m1"
    assert all_settings["searxng_url"] == "http://localhost:8080"
    assert set(all_settings) == set(settings_service.DEFAULTS)