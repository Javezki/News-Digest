"""Tests for APScheduler wiring: resync add/update/remove and job shape.

Jobs are never waited on; the job function is inspected/called directly.
"""

import pytest

from app import pipeline, prompts, scheduler as scheduler_mod


@pytest.fixture()
def sched(db_path):
    s = scheduler_mod.DigestScheduler()
    s.start()
    yield s
    s.shutdown()


def _jobs(sched):
    return {job.id: job for job in sched.scheduler.get_jobs()}


def test_resync_adds_job_for_enabled_prompt_only(sched):
    p1 = prompts.create_prompt("topic1", "09:00")
    prompts.create_prompt("topic2", "18:30", enabled=False)

    sched.resync_jobs()
    jobs = _jobs(sched)

    assert set(jobs) == {str(p1.id)}
    job = jobs[str(p1.id)]
    assert job.func is scheduler_mod.run_scheduled_digest
    assert job.args == (p1.id,)
    assert "hour='9'" in str(job.trigger)
    assert "minute='0'" in str(job.trigger)


def test_resync_updates_trigger_when_run_time_changes(sched):
    p = prompts.create_prompt("topic1", "09:00")
    sched.resync_jobs()
    assert "hour='9'" in str(_jobs(sched)[str(p.id)].trigger)

    prompts.update_prompt(p.id, run_time="10:15")
    sched.resync_jobs()
    trigger = str(_jobs(sched).get(str(p.id)).trigger)
    assert "hour='10'" in trigger
    assert "minute='15'" in trigger


def test_resync_removes_job_when_prompt_disabled_or_deleted(sched):
    p = prompts.create_prompt("topic1", "09:00")
    sched.resync_jobs()
    assert str(p.id) in _jobs(sched)

    prompts.update_prompt(p.id, enabled=False)
    sched.resync_jobs()
    assert str(p.id) not in _jobs(sched)

    # Re-enable, then delete: job must be removed again.
    prompts.update_prompt(p.id, enabled=True)
    sched.resync_jobs()
    assert str(p.id) in _jobs(sched)

    prompts.delete_prompt(p.id)
    sched.resync_jobs()
    assert str(p.id) not in _jobs(sched)


def test_job_function_runs_digest_and_swallows_errors(sched, db_path, monkeypatch):
    p = prompts.create_prompt("topic1", "09:00")
    calls = []
    monkeypatch.setattr(
        pipeline, "run_digest", lambda prompt_id: calls.append(prompt_id)
    )
    scheduler_mod.run_scheduled_digest(p.id)
    assert calls == [p.id]

    def boom(prompt_id):
        raise RuntimeError("boom")

    monkeypatch.setattr(pipeline, "run_digest", boom)
    scheduler_mod.run_scheduled_digest(999)  # must not raise