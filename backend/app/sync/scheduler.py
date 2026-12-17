"""In-process scheduler: all jobs or a single news-only worker (one instance)."""

import logging
import sys
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.base import BaseScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import func, select

from app.config import settings
from app.sync import jobs, review_notices  # noqa: F401  (jobs registers feature jobs)
from app.sync.registry import JOBS
from app.sync.runner import RecoveryIncomplete, recover_interrupted_runs, run_job

logger = logging.getLogger(__name__)

# Rows a stopped process left 'running' are closed at start and then every 10 minutes: a run
# whose heartbeat is still fresh at start (killed seconds before a restart) closes once it
# expires (runner.HEARTBEAT_EXPIRY).
RECOVERY_INTERVAL = timedelta(minutes=10)
RECOVERY_JOB_ID = "sync_runs_recovery"
REVIEW_NOTICES_JOB_ID = "review_notices"
REVIEW_NOTICES_INTERVAL = timedelta(minutes=1)


class _JournalHandler(logging.StreamHandler):
    """Writes to the current stderr (systemd journal), looked up at each record."""

    @property
    def stream(self):  # type: ignore[override]
        return sys.stderr

    @stream.setter
    def stream(self, _value) -> None:
        pass


def _show_scheduler_diagnostics() -> None:
    """Send only this module's start-up diagnostics to the server journal at INFO.

    Under uvicorn the app loggers have no handler, so INFO lines were dropped. All app INFO
    would add a line per API call, so only scheduler start, catch-up and clean-up results
    are shown (Codex 교차 검증 2026-12-13 B ③).
    """
    if not any(isinstance(h, _JournalHandler) for h in logger.handlers):
        handler = _JournalHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    # One path to the journal: never also through a root handler (no duplicate lines).
    logger.propagate = False


def recover_and_report(when: str) -> list[int] | None:
    """Run the clean-up and log its result: none, how many, or how far it got before failing."""
    try:
        recovered = recover_interrupted_runs()
    except RecoveryIncomplete as exc:  # never fails the caller (start-up or the periodic job)
        logger.warning(
            "%s run recovery failed after %d run(s) marked failed%s: %s",
            when, len(exc.recovered), _ids(exc.recovered),
            type(exc.__cause__).__name__ if exc.__cause__ else "error",
        )
        return None
    if recovered or when == "Startup":
        logger.info(
            "%s run recovery: %d interrupted run(s) marked failed%s",
            when, len(recovered), _ids(recovered),
        )
    return recovered


def _ids(run_ids: list[int]) -> str:
    return f" ({', '.join(map(str, run_ids))})" if run_ids else ""

# Startup catch-up: after downtime, collection jobs whose last successful run is older than
# one period run right away instead of waiting a full interval (2026-11-16: five days of
# stale schedule and expired news after the backend was off). Short polling jobs need no
# catch-up, and TOP 5 jobs keep their fixed Monday slots: a missed slot is published as a
# delay and recovered manually (TOP 5 policy), never re-run automatically here.
CATCH_UP_MIN_PERIOD = timedelta(minutes=10)
CATCH_UP_STAGGER = timedelta(seconds=15)
# Jobs of a news-only worker (NEWS_SCHEDULER_ENABLED): collection and the expiry clean-up.
NEWS_JOBS = ("news", "news_expire")
# Clock jobs whose missed slots must not be made up at start-up (the pre-kickoff lineup
# checks are tied to minutes before each kickoff, 04 8).
NO_CATCH_UP = ("prematch_lineups",
               # paid (Gemini): only in its own slot, never right after a deploy (⑥)
               "player_names_daily",
               # its own slots keep clear of the 14:00-16:30 KST jobs (04)
               "lineup_team_records")


def _catch_up_eligible(job_id: str, trigger: object) -> bool:
    if job_id.startswith("top5") or job_id in NO_CATCH_UP:
        return False
    return not (isinstance(trigger, IntervalTrigger) and trigger.interval < CATCH_UP_MIN_PERIOD)


def _is_overdue(trigger: object, last_success: datetime | None, now: datetime) -> bool:
    """True when at least one scheduled time has passed since the last successful run."""
    if last_success is None:
        return True
    if isinstance(trigger, IntervalTrigger):
        return last_success + trigger.interval <= now
    following = trigger.get_next_fire_time(None, last_success + timedelta(seconds=1))
    return following is not None and following <= now


def catch_up_overdue(
    scheduler: BaseScheduler, last_success: Mapping[str, datetime], now: datetime
) -> list[str]:
    """Move overdue jobs' next run to now (staggered). Returns the job ids moved."""
    moved = []
    for job in scheduler.get_jobs():
        if not _catch_up_eligible(job.id, job.trigger):
            continue
        if _is_overdue(job.trigger, last_success.get(job.id), now):
            job.modify(next_run_time=now + CATCH_UP_STAGGER * len(moved))
            moved.append(job.id)
    return moved


def last_successful_runs() -> dict[str, datetime]:
    from app.db.session import get_sessionmaker
    from app.models.sync_run import SyncRun

    with get_sessionmaker()() as session:
        rows = session.execute(
            select(SyncRun.job, func.max(SyncRun.started_at))
            .where(SyncRun.status == "succeeded")
            .group_by(SyncRun.job)
        ).all()
    return {job: started for job, started in rows}


def build_scheduler(*, news_only: bool = False) -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone="UTC")
    for spec in JOBS.values():
        if spec.schedule is None or (news_only and spec.name not in NEWS_JOBS):
            continue
        scheduler.add_job(
            run_job,
            args=[spec.name],
            id=spec.name,
            # Never queue overlapping or missed runs; the advisory lock guards other hosts.
            max_instances=1,
            coalesce=True,
            replace_existing=True,
            **dict(spec.schedule),
        )
    return scheduler


def start_scheduler() -> BackgroundScheduler | None:
    if not (settings.scheduler_enabled or settings.news_scheduler_enabled):
        return None
    _show_scheduler_diagnostics()
    # Before any job starts here: rows a stopped process left 'running' become failed.
    recover_and_report("Startup")
    scheduler = build_scheduler(news_only=not settings.scheduler_enabled)
    scheduler.start()
    logger.info("Sync scheduler started with %d job(s)", len(scheduler.get_jobs()))
    try:
        moved = catch_up_overdue(scheduler, last_successful_runs(), datetime.now(UTC))
    except Exception as exc:  # noqa: BLE001 - startup must not fail on the catch-up query
        logger.warning("Startup catch-up skipped: %s", type(exc).__name__)
    else:
        if moved:
            logger.info("Startup catch-up: running overdue job(s) now: %s", ", ".join(moved))
    # Added after the catch-up so it is never moved; not a sync job, so no sync_runs row.
    scheduler.add_job(
        recover_and_report,
        "interval",
        args=["Periodic"],
        id=RECOVERY_JOB_ID,
        seconds=RECOVERY_INTERVAL.total_seconds(),
        max_instances=1,
        coalesce=True,
        replace_existing=True,
    )
    if settings.scheduler_enabled:  # the one collecting server, so no notice is sent twice
        scheduler.add_job(
            review_notices.run,
            "interval",
            id=REVIEW_NOTICES_JOB_ID,
            seconds=REVIEW_NOTICES_INTERVAL.total_seconds(),
            max_instances=1,
            coalesce=True,
            replace_existing=True,
        )
    return scheduler
