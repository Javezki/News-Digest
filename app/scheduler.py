"""APScheduler wiring: one daily cron job per enabled prompt.

Public API (used by T6 routes and T7 web UI):
- DigestScheduler: start()/shutdown()/resync_jobs(); jobs are keyed by
  str(prompt_id) so resync can add/update/remove deterministically.
- run_scheduled_digest(prompt_id): job entry point; logs and swallows
  errors so a failed run never kills the scheduler.

BackgroundScheduler runs in its own thread — no asyncio integration needed.
"""

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app import pipeline, prompts

logger = logging.getLogger(__name__)


def run_scheduled_digest(prompt_id: int) -> None:
    """Scheduled job body: run the digest, never propagate exceptions."""
    try:
        pipeline.run_digest(prompt_id)
    except Exception:
        logger.exception("Scheduled digest failed for prompt %s", prompt_id)


class DigestScheduler:
    """Owns the BackgroundScheduler and syncs its jobs to the prompts table."""

    def __init__(self):
        self.scheduler = BackgroundScheduler()

    def start(self) -> None:
        self.scheduler.start()
        self.resync_jobs()

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    def resync_jobs(self) -> None:
        """Add/update jobs for enabled prompts; remove jobs for the rest."""
        enabled = {p.id: p for p in prompts.list_prompts() if p.enabled}

        for job in list(self.scheduler.get_jobs()):
            if int(job.id) not in enabled:
                self.scheduler.remove_job(job.id)

        for prompt_id, prompt in enabled.items():
            job_id = str(prompt_id)
            hour, minute = (int(part) for part in prompt.run_time.split(":"))
            trigger = CronTrigger(hour=hour, minute=minute)
            if self.scheduler.get_job(job_id) is None:
                self.scheduler.add_job(
                    run_scheduled_digest,
                    trigger,
                    id=job_id,
                    args=(prompt_id,),
                    replace_existing=True,
                )
            else:
                self.scheduler.reschedule_job(job_id, trigger=trigger)