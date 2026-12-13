"""Collection job registry. Feature chats add jobs with @register_job (guide §6.5)."""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Connection, event
from sqlalchemy.orm import Session

from app.providers.api_football import ApiFootballClient

logger = logging.getLogger(__name__)

# Jobs on the highest budget priority: live scores and the weekly TOP 5 (10 SEO A).
LIVE_JOBS = frozenset({"fixtures_live"})


def job_bucket(job: str) -> str:
    """The shared-budget bucket of a job: 'live' for live scores and every TOP 5 job,
    'scheduled' for the rest (manual and force runs included)."""
    if job in LIVE_JOBS or job.startswith("top5"):
        return "live"
    if not job:
        logger.warning("API-Football client without a job name: counted as scheduled")
    return "scheduled"


class OwnershipLost(Exception):  # noqa: N818 - names the state the run is in
    """The run no longer owns its sync_runs row (closed elsewhere, or its heartbeat could
    not be refreshed): it must not save or send anything more. Safe to store."""


def _no_guard() -> None:
    return None


def _guard_session(
    session: Session,
    guard: Callable[[], None],
    guard_write: Callable[[Session | Connection | None], None] | None = None,
) -> Session:
    if isinstance(session, Session):
        if guard_write is None:
            event.listen(session, "before_commit", lambda _session: guard())
        else:
            event.listen(session, "before_commit", guard_write)
    return session


@dataclass
class JobContext:
    session: Session
    params: Mapping[str, Any]
    # The running job's name: decides its budget priority (`job_bucket`).
    job: str = ""
    # Requests to providers without a tracked client (e.g. Brave news), added by the job.
    other_api_requests: int = 0
    # What the job did that a later run needs (e.g. the news queries sent), saved into this
    # run's sync_runs.params next to the parameters, also when the job fails part-way.
    recorded: dict[str, Any] = field(default_factory=dict)
    # Raises OwnershipLost once the run lost its row (runner heartbeat): checked before every
    # commit of the job's sessions and before every API-Football request.
    guard: Callable[[], None] = _no_guard
    guard_write: Callable[[Session | Connection | None], None] | None = None
    _clients: list[ApiFootballClient] = field(default_factory=list, init=False)

    def api_football(self, **kwargs: Any) -> ApiFootballClient:
        """Client whose network attempts are counted into sync_runs.api_requests,
        even when the job fails part-way. Its budget bucket follows the job, also when the
        job hands this method to worker threads as a client factory (TOP 5)."""
        kwargs.setdefault("bucket", job_bucket(self.job))
        client = ApiFootballClient(**kwargs)
        client.before_request = self.guard
        self._clients.append(client)
        return client

    def guarded_sessions(self, factory: Callable[[], Session]) -> Callable[[], Session]:
        """Session factory whose sessions refuse to commit once the run lost its row, for
        jobs that open their own sessions (TOP 5)."""

        def make() -> Session:
            return _guard_session(factory(), self.guard, self.guard_write)

        return make

    @property
    def api_requests(self) -> int:
        return self.other_api_requests + sum(c.request_count for c in self._clients)

    def close(self) -> None:
        for client in self._clients:
            client.close()


JobFunc = Callable[[JobContext], None]
# Cheap DB-only check before a scheduled run, e.g. "is any match live?". False skips the run
# without a sync_runs row so frequent idle checks do not flood the table.
Precheck = Callable[[Session, Mapping[str, Any]], bool]


class JobPartialFailure(Exception):
    """Some units of a job failed while others were saved. The message must be safe to
    store (identifiers and counts only), because the runner keeps it in sync_runs."""


@dataclass(frozen=True)
class JobSpec:
    name: str
    func: JobFunc
    description: str = ""
    # APScheduler trigger kwargs, e.g. {"trigger": "interval", "minutes": 30}.
    # None = manual only (CLI).
    schedule: Mapping[str, Any] | None = None
    default_params: Mapping[str, Any] = field(default_factory=dict)
    precheck: Precheck | None = None


JOBS: dict[str, JobSpec] = {}


def register_job(
    name: str,
    *,
    description: str = "",
    schedule: Mapping[str, Any] | None = None,
    default_params: Mapping[str, Any] | None = None,
    precheck: Precheck | None = None,
) -> Callable[[JobFunc], JobFunc]:
    """Register an idempotent job function `func(ctx: JobContext) -> None`."""

    def decorator(func: JobFunc) -> JobFunc:
        if name in JOBS:
            raise ValueError(f"Duplicate sync job: {name}")
        JOBS[name] = JobSpec(
            name, func, description, schedule, dict(default_params or {}), precheck
        )
        return func

    return decorator
