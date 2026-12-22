"""Runs one registered job: advisory lock -> sync_runs record -> job -> final status.

The runner is independent of how it is triggered (CLI, APScheduler, or a platform cron
chosen at deployment), so the trigger can change without touching job code.

Ownership (10 운영 보완, Codex 교차 검증 2026-12-13): the advisory lock lives on its own
connection, so losing only that connection must not let a second run start or a live run be
closed. A run therefore owns its 'running' row through a heartbeat:

- it refreshes `heartbeat_at` with the database clock about once a minute, until its job
  body has really returned (a scheduler shutdown does not end it early);
- whoever takes over (a new run of the job, or the clean-up) must hold the job lock, lock the
  job's 'running' rows (SELECT ... FOR UPDATE) and judge them with the database clock: a row
  with a fresh heartbeat blocks the takeover, an expired one is closed in that transaction;
- a run that sees its row closed, or that could not refresh its heartbeat for half the expiry,
  stops before its next save or guarded provider request. The save checks the run row in its
  own transaction. Requests already sent cannot be taken back;
- the final record changes the row only while it is still 'running', and the outcome
  returned is what the row ends up saying.
"""

import hashlib
import logging
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Connection, Engine, func, select, text
from sqlalchemy.orm import Session

from app.models.sync_run import SyncRun
from app.providers.api_football import ApiFootballError
from app.sync.registry import JOBS, JobContext, JobPartialFailure, OwnershipLost, _guard_session

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], Session]
LockFactory = Callable[[str], AbstractContextManager[bool | Connection]]

HEARTBEAT_INTERVAL = timedelta(seconds=60)
HEARTBEAT_EXPIRY = timedelta(minutes=10)
# A run that could not refresh for this long stops itself, well before others may take over.
SELF_FENCE_AFTER = HEARTBEAT_EXPIRY / 2
INTERRUPTED_SUMMARY = "Interrupted: server restarted"
LOCKED_SUMMARY = "Another run of this job holds the lock"
LIVE_RUN_SUMMARY = "A live run of this job is still reporting"
# Bookkeeping statements (not the job's own work) must not hang (Codex 권장 2026-12-13).
BOOKKEEPING_STATEMENT_TIMEOUT = "10s"


@dataclass(frozen=True)
class RunOutcome:
    job: str
    status: str  # succeeded | failed | skipped
    run_id: int | None
    api_requests: int
    error_summary: str | None = None


class RecoveryIncomplete(Exception):  # noqa: N818 - reads as a state, like the log line
    """The clean-up stopped early; `recovered` holds the ids already committed as failed."""

    def __init__(self, recovered: list[int]):
        super().__init__(f"{len(recovered)} run(s) recovered before the failure")
        self.recovered = recovered


def advisory_lock_key(job: str) -> int:
    """Stable signed 64-bit key for pg_try_advisory_lock."""
    digest = hashlib.sha256(f"kicktab-sync:{job}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def _set_timeout(executor: Any) -> None:
    executor.execute(text(f"SET LOCAL statement_timeout = '{BOOKKEEPING_STATEMENT_TIMEOUT}'"))


def _job_lock(engine: Engine) -> LockFactory:
    """Session-level advisory lock held on its own connection for the job's duration.

    The lock state counts as unknown until the server's answer is read, and as held until
    the unlock returns true. A connection whose state is not known to be free is invalidated
    instead of going back to the pool; the server drops a session lock with its connection.
    """

    @contextmanager
    def lock(job: str) -> Iterator[bool | Connection]:
        key = advisory_lock_key(job)
        with engine.connect() as connection:
            state = "unknown"  # unknown | held | free
            try:
                _set_timeout(connection)
                acquired = connection.execute(
                    text("SELECT pg_try_advisory_lock(:key)"), {"key": key}
                ).scalar()
                if not isinstance(acquired, bool):
                    raise RuntimeError("Unexpected advisory lock result")
                state = "held" if acquired else "free"
                if not acquired:
                    connection.commit()
                yield connection if acquired else False
            finally:
                try:
                    if state == "held" and not connection.invalidated:
                        _set_timeout(connection)
                        released = connection.execute(
                            text("SELECT pg_advisory_unlock(:key)"), {"key": key}
                        ).scalar()
                        connection.commit()
                        if released is True:
                            state = "free"
                        else:
                            logger.warning("Sync lock for %s was not held at release", job)
                except Exception as exc:  # noqa: BLE001 - the connection is dropped below
                    logger.warning("Sync lock release for %s failed: %s", job, type(exc).__name__)
                finally:
                    if state != "free":
                        connection.invalidate()

    return lock


def pg_advisory_lock(engine: Engine) -> Callable[[str], AbstractContextManager[bool]]:
    """A session lock for callers that do not write a run record on its connection."""
    job_lock = _job_lock(engine)

    @contextmanager
    def lock(job: str) -> Iterator[bool]:
        with job_lock(job) as acquired:
            if not isinstance(acquired, bool):
                acquired.commit()
            yield bool(acquired)

    return lock


@contextmanager
def waiting_lock(job: str, wait: timedelta) -> Iterator[bool]:
    """The job's lock for a short piece of other work, waiting for a run to end. False: it was
    still held after `wait`."""
    from app.db.session import get_engine

    lock = pg_advisory_lock(get_engine())
    end = time.monotonic() + wait.total_seconds()
    while True:
        with lock(job) as acquired:
            if acquired:
                yield True
                return
        if time.monotonic() >= end:
            yield False
            return
        time.sleep(2)


def _record_session(factory: SessionFactory, acquired: bool | Connection) -> Session:
    if isinstance(acquired, Connection):
        # The advisory lock and admission start in the same database transaction.
        # Do not let SQLAlchemy reconnect on a different backend between the two.
        return Session(bind=acquired, join_transaction_mode="control_fully", expire_on_commit=False)
    return factory()


def _defaults(
    session_factory: SessionFactory | None, lock_factory: LockFactory | None
) -> tuple[SessionFactory, LockFactory]:
    if session_factory is None or lock_factory is None:
        from app.db.session import get_engine, get_sessionmaker

        session_factory = session_factory or get_sessionmaker()
        lock_factory = lock_factory or _job_lock(get_engine())
    return session_factory, lock_factory


def _db_now(session: Session | Connection) -> datetime:
    """The database clock (clock_timestamp: real time, not the transaction start), so hosts
    with different clocks judge heartbeats alike."""
    return session.scalar(select(func.clock_timestamp()))


def _expired(run: SyncRun, cutoff: datetime) -> bool:
    # Rows written before the heartbeat column are judged by their start. A row with no
    # time at all is treated as live: never close what cannot be judged.
    sign = run.heartbeat_at or run.started_at
    return sign is not None and sign < cutoff


def _close(run: SyncRun, now: datetime) -> None:
    run.status = "failed"
    run.finished_at = now
    run.error_summary = INTERRUPTED_SUMMARY


def _locked_running_rows(session: Session, job: str) -> list[SyncRun]:
    statement = (
        select(SyncRun)
        .where(SyncRun.job == job, SyncRun.status == "running")
        .order_by(SyncRun.id)
        .with_for_update()
    )
    return [run for run in session.scalars(statement) if run.job == job and run.status == "running"]


class _Ownership:
    """Heartbeat of one run plus the fence its own work checks before saving and sending."""

    def __init__(self, session_factory: SessionFactory, run_id: int, last_ok: float | None = None):
        self._session_factory = session_factory
        self._run_id = run_id
        self._stop = threading.Event()
        self._lost: str | None = None
        self._last_ok = time.monotonic() if last_ok is None else last_ok
        self._thread = threading.Thread(
            target=self._loop, name=f"sync-heartbeat-{run_id}", daemon=True
        )

    def ensure(self) -> None:
        stale = time.monotonic() - self._last_ok > SELF_FENCE_AFTER.total_seconds()
        if self._lost is None and stale:
            self._lost = "heartbeat not refreshed"
        if self._lost is not None:
            raise OwnershipLost(f"run {self._run_id}: {self._lost}; stopped")

    def guard_write(self, executor: Session | Connection | None) -> None:
        self.ensure()
        if executor is None:
            return
        autoflush = executor.no_autoflush if isinstance(executor, Session) else nullcontext()
        with autoflush:
            row = executor.execute(
                select(SyncRun.status, func.coalesce(SyncRun.heartbeat_at, SyncRun.started_at))
                .where(SyncRun.id == self._run_id)
                .with_for_update()
            ).one_or_none()
            if row is None or row[0] != "running":
                self._lost = "row closed by another process"
            elif row[1] is None or row[1] < _db_now(executor) - HEARTBEAT_EXPIRY:
                self._lost = "heartbeat expired"
        self.ensure()

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._lost = self._lost or "job finished"
        self._stop.set()
        self._thread.join(timeout=HEARTBEAT_INTERVAL.total_seconds() + 15)

    def _loop(self) -> None:
        while not self._stop.wait(HEARTBEAT_INTERVAL.total_seconds()):
            try:
                self.ensure()
                with self._session_factory() as session:
                    _set_timeout(session)
                    run = session.get(SyncRun, self._run_id, with_for_update=True)
                    if run is None or run.status != "running":
                        self._lost = "row closed by another process"
                        return
                    sampled = time.monotonic()
                    now = _db_now(session)
                    self.ensure()
                    if _expired(run, now - HEARTBEAT_EXPIRY):
                        self._lost = "heartbeat expired"
                        return
                    run.heartbeat_at = now
                    session.commit()
                # A delayed reply must not make an old DB sample look recent.
                self._last_ok = sampled
            except OwnershipLost:
                return
            except Exception as exc:  # noqa: BLE001 - retried next interval; ensure() fences
                logger.warning("Sync heartbeat %s failed: %s", self._run_id, type(exc).__name__)


def recover_interrupted_runs(
    *,
    session_factory: SessionFactory | None = None,
    lock_factory: LockFactory | None = None,
) -> list[int]:
    """Mark stopped 'running' rows failed. Returns the ids changed.

    A row is closed only while its job lock is held here (no process holds the job) and,
    with the job's running rows locked, its heartbeat is older than HEARTBEAT_EXPIRY by the
    database clock (no process is still reporting for it). Raises RecoveryIncomplete,
    carrying the ids already committed, if anything fails part way (setup included).
    """
    recovered: list[int] = []
    try:
        session_factory, lock_factory = _defaults(session_factory, lock_factory)
        with session_factory() as session:
            _set_timeout(session)
            cutoff = _db_now(session) - HEARTBEAT_EXPIRY
            statement = select(SyncRun).where(
                SyncRun.status == "running",
                func.coalesce(SyncRun.heartbeat_at, SyncRun.started_at) < cutoff,
            )
            jobs = sorted(
                {
                    run.job
                    for run in session.scalars(statement)
                    if run.status == "running" and _expired(run, cutoff)
                }
            )
        for job in jobs:
            with lock_factory(job) as acquired:
                if not acquired:
                    logger.info("Sync job %s is running elsewhere; its running row is kept", job)
                    continue
                closed: list[int] = []
                with _record_session(session_factory, acquired) as session:
                    _set_timeout(session)
                    rows = _locked_running_rows(session, job)
                    now = _db_now(session)
                    for run in rows:
                        if _expired(run, now - HEARTBEAT_EXPIRY):
                            _close(run, now)
                            closed.append(run.id)
                    session.commit()
                recovered.extend(closed)
    except Exception as exc:
        raise RecoveryIncomplete(recovered) from exc
    return recovered


def _summary(exc: BaseException) -> str:
    # Our own provider errors are written to be safe to store; others keep the type only.
    if isinstance(exc, ApiFootballError | JobPartialFailure | OwnershipLost):
        return f"{type(exc).__name__}: {str(exc)[:300]}"
    return type(exc).__name__


def run_job(
    name: str,
    params: Mapping[str, Any] | None = None,
    *,
    session_factory: SessionFactory | None = None,
    lock_factory: LockFactory | None = None,
) -> RunOutcome:
    if name not in JOBS:
        raise KeyError(f"Unknown sync job: {name}")
    spec = JOBS[name]
    merged = {**spec.default_params, **(params or {})}

    session_factory, lock_factory = _defaults(session_factory, lock_factory)

    if spec.precheck is not None:
        with session_factory() as check_session:
            if not spec.precheck(check_session, merged):
                return RunOutcome(name, "skipped", None, 0, "Precheck: nothing to do")

    with lock_factory(name) as acquired:
        with _record_session(session_factory, acquired) as record_session:
            _set_timeout(record_session)
            skip_reason = None if acquired else LOCKED_SUMMARY
            rows = _locked_running_rows(record_session, name) if acquired else []
            sampled = time.monotonic()
            now = _db_now(record_session)
            if acquired:
                # Takeover check: job lock held, the job's running rows locked, DB clock.
                if any(not _expired(run, now - HEARTBEAT_EXPIRY) for run in rows):
                    skip_reason = LIVE_RUN_SUMMARY
                else:
                    for run in rows:
                        _close(run, now)
            run = SyncRun(job=name, params=merged, status="skipped" if skip_reason else "running")
            if skip_reason:
                run.finished_at = now
                run.error_summary = skip_reason
            else:
                run.heartbeat_at = now
            record_session.add(run)
            record_session.commit()
            run_id = run.id
        if skip_reason:
            logger.info("Sync job %s skipped: %s", name, skip_reason)
            return RunOutcome(name, "skipped", run_id, 0, skip_reason)

        owner = _Ownership(session_factory, run_id, sampled)
        owner.start()
        ctx: JobContext | None = None
        status, error = "succeeded", None
        try:
            try:
                with session_factory() as job_session:
                    ctx = JobContext(
                        session=_guard_session(job_session, owner.ensure, owner.guard_write),
                        params=merged,
                        job=name,
                        guard=owner.ensure,
                        guard_write=owner.guard_write,
                    )
                    try:
                        ctx.guard()
                        spec.func(ctx)
                        ctx.guard()
                    finally:
                        ctx.close()
            except Exception as exc:  # noqa: BLE001 - every failure is recorded, then reported
                status, error = "failed", _summary(exc)
                logger.warning("Sync job %s failed: %s", name, error)
        finally:
            owner.stop()

        api_requests = ctx.api_requests if ctx else 0
        with session_factory() as record_session:
            _set_timeout(record_session)
            run = record_session.get(SyncRun, run_id, with_for_update=True)
            if run is not None and run.status == "running":
                if ctx is not None and ctx.recorded:
                    # The row may hold more than the job was started with: what the job saved
                    # there itself with its rows (video backfill) stays.
                    run.params = {**(run.params or {}), **ctx.recorded}
                run.status = status
                run.finished_at = _db_now(record_session)
                run.api_requests = api_requests
                run.error_summary = error
                record_session.commit()
            elif run is not None:
                # Closed meanwhile (judged stopped): keep that record and report it.
                logger.warning(
                    "Sync job %s run %s was already closed as %s; its %s result is not stored",
                    name,
                    run_id,
                    run.status,
                    status,
                )
                status, error = run.status, run.error_summary
                api_requests = run.api_requests or 0
        return RunOutcome(name, status, run_id, api_requests, error)
