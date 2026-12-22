"""Daily automatic refresh."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from . import db
from .config import settings
from .pipeline import run_scan, run_scan_in_background

log = logging.getLogger(__name__)

JOB_ID = "daily-scan"
_scheduler: BackgroundScheduler | None = None


def _parse_time(value: str) -> tuple[int, int]:
    hour, _, minute = value.partition(":")
    return int(hour), int(minute or 0)


def start() -> BackgroundScheduler:
    global _scheduler
    hour, minute = _parse_time(settings.daily_refresh_time)
    _scheduler = BackgroundScheduler(timezone=settings.timezone)
    _scheduler.add_job(
        run_scan,
        CronTrigger(hour=hour, minute=minute, timezone=settings.timezone),
        id=JOB_ID,
        kwargs={"trigger": "scheduled"},
        max_instances=1,
        coalesce=True,
        misfire_grace_time=3600,
    )
    _scheduler.start()
    log.info("Daily scan scheduled at %s (%s)", settings.daily_refresh_time, settings.timezone)
    _catch_up()
    return _scheduler


def _catch_up() -> None:
    """If the server was off at refresh time, scan once at startup."""
    last = db.last_run(finished_only=True)
    if last and last["status"] in ("ok", "partial"):
        finished = datetime.fromisoformat(last["finished_at"])
        if datetime.now(timezone.utc) - finished < timedelta(hours=settings.catch_up_hours):
            return
    log.info("No recent scan found; starting one now")
    run_scan_in_background(trigger="startup")


def next_run_time() -> str | None:
    if not _scheduler:
        return None
    job = _scheduler.get_job(JOB_ID)
    if not job or not job.next_run_time:
        return None
    return job.next_run_time.isoformat()


def shutdown() -> None:
    if _scheduler:
        _scheduler.shutdown(wait=False)
