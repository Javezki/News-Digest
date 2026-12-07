"""Prompt CRUD tests.

Each test targets a specific failure mode:
- create/list/get round-trip: catches broken insert or row mapping.
- run_time validation: catches accepting invalid "HH:MM" values.
- update partial fields: catches clobbering unspecified fields.
- delete: catches missing rows or over-deletion.
- get missing id: catches returning None-as-success silently.
"""

import pytest

from app import prompts


def test_create_and_get_roundtrip(db_path):
    p = prompts.create_prompt(topic="AI news", run_time="07:30")
    assert p.id is not None
    assert p.topic == "AI news"
    assert p.run_time == "07:30"
    assert p.enabled is True

    fetched = prompts.get_prompt(p.id)
    assert fetched is not None
    assert fetched.topic == "AI news"
    assert fetched.run_time == "07:30"


def test_list_prompts_returns_all_created(db_path):
    prompts.create_prompt(topic="a", run_time="06:00")
    prompts.create_prompt(topic="b", run_time="18:45")
    listed = prompts.list_prompts()
    assert [p.topic for p in listed] == ["a", "b"]


@pytest.mark.parametrize("bad", ["7:30", "24:00", "12:60", "noon", "", "12:00:00"])
def test_create_rejects_invalid_run_time(db_path, bad):
    with pytest.raises(ValueError):
        prompts.create_prompt(topic="x", run_time=bad)


def test_update_changes_only_given_fields(db_path):
    p = prompts.create_prompt(topic="old", run_time="09:00")
    updated = prompts.update_prompt(p.id, topic="new")
    assert updated.topic == "new"
    assert updated.run_time == "09:00"  # untouched
    assert updated.enabled is True

    updated2 = prompts.update_prompt(p.id)
    assert updated2.enabled is False  # toggle when nothing else given


def test_update_rejects_invalid_run_time(db_path):
    p = prompts.create_prompt(topic="t", run_time="09:00")
    with pytest.raises(ValueError):
        prompts.update_prompt(p.id, run_time="99:99")


def test_delete_removes_prompt(db_path):
    p = prompts.create_prompt(topic="gone", run_time="10:00")
    prompts.delete_prompt(p.id)
    assert prompts.get_prompt(p.id) is None
    assert prompts.list_prompts() == []


def test_get_missing_returns_none(db_path):
    assert prompts.get_prompt(999) is None


def test_delete_missing_raises(db_path):
    with pytest.raises(KeyError):
        prompts.delete_prompt(12345)