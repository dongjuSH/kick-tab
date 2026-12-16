import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import Connection, create_engine
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.sync_run import SyncRun
from app.providers.api_football import ApiFootballClient, ApiFootballUnavailable
from app.sync import __main__ as cli
from app.sync import runner, scheduler
from app.sync.registry import JOBS, JobContext, OwnershipLost, register_job
from app.sync.runner import (
    HEARTBEAT_EXPIRY,
    INTERRUPTED_SUMMARY,
    LIVE_RUN_SUMMARY,
    RecoveryIncomplete,
    advisory_lock_key,
    pg_advisory_lock,
    recover_interrupted_runs,
    run_job,
)

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
STALE = NOW - HEARTBEAT_EXPIRY - timedelta(minutes=1)
FRESH = NOW - timedelta(minutes=1)


class FakeSession:
    """Minimal stand-in for a SQLAlchemy session storing SyncRun rows in a dict."""

    statements: list = []
    # The database clock (_db_now); None = the real time.
    clock: datetime | None = None
    # Called when the job's running rows are read FOR UPDATE (a row lock wait in Postgres).
    on_row_lock = None

    def __init__(self, store: dict[int, SyncRun]):
        self.store = store

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def add(self, obj):
        if isinstance(obj, SyncRun):
            obj.id = obj.id or len(self.store) + 1
            self.store[obj.id] = obj

    def commit(self):
        pass

    def get(self, _model, key, **_options):
        return self.store.get(key)

    def execute(self, statement, *_args):
        self.statements.append(statement)

    def scalar(self, statement):
        self.statements.append(statement)
        return FakeSession.clock or datetime.now(UTC)

    def scalars(self, statement):
        # The database filters by status; the fake returns every row so the code's own
        # status check is exercised too.
        self.statements.append(statement)
        if getattr(statement, "_for_update_arg", None) is not None and FakeSession.on_row_lock:
            FakeSession.on_row_lock()
        return sorted(self.store.values(), key=lambda run: run.id)


@pytest.fixture(autouse=True)
def fake_db_clock():
    FakeSession.clock, FakeSession.on_row_lock = NOW, None
    yield
    FakeSession.clock, FakeSession.on_row_lock = None, None


@pytest.fixture
def store():
    return {}


@pytest.fixture
def factories(store):
    def session_factory():
        return FakeSession(store)

    def lock_factory(acquired=True):
        @contextmanager
        def lock(_job):
            yield acquired

        return lock

    return session_factory, lock_factory


@pytest.fixture
def temp_job():
    names: list[str] = []

    def add(name, func, **kwargs):
        register_job(name, **kwargs)(func)
        names.append(name)

    yield add
    for name in names:
        JOBS.pop(name, None)


def test_successful_run_is_recorded(store, factories, temp_job):
    session_factory, lock_factory = factories

    def job(ctx):
        assert ctx.params == {"season": "2026", "date": "today"}
        ctx.other_api_requests += 4

    temp_job("test-ok", job, default_params={"season": "2025", "date": "today"})
    outcome = run_job(
        "test-ok", {"season": "2026"}, session_factory=session_factory, lock_factory=lock_factory()
    )
    assert outcome.status == "succeeded"
    run = store[outcome.run_id]
    assert (run.job, run.status, run.api_requests, run.error_summary) == (
        "test-ok",
        "succeeded",
        4,
        None,
    )
    assert run.params == {"season": "2026", "date": "today"}
    assert run.finished_at is not None


def test_what_a_job_recorded_is_kept_in_params_even_when_it_fails(store, factories, temp_job):
    """The news job lists the queries it sent a request for (2026-12-03)."""
    session_factory, lock_factory = factories

    def job(ctx):
        ctx.recorded["requests"] = [["라리가", "2026-12-03T00:00:01+00:00"]]
        ctx.other_api_requests += 1
        raise ApiFootballUnavailable("API-Football /fixtures returned HTTP 503")

    temp_job("test-recorded", job, default_params={"force": "false"})
    outcome = run_job("test-recorded", session_factory=session_factory, lock_factory=lock_factory())
    run = store[outcome.run_id]
    assert run.status == "failed" and run.params == {
        "force": "false",
        "requests": [["라리가", "2026-12-03T00:00:01+00:00"]],
    }


def test_failed_run_keeps_request_count_and_safe_summary(store, factories, temp_job):
    session_factory, lock_factory = factories

    def job(ctx):
        ctx.other_api_requests += 2
        raise ApiFootballUnavailable("API-Football /fixtures returned HTTP 503")

    temp_job("test-fail", job)
    outcome = run_job("test-fail", session_factory=session_factory, lock_factory=lock_factory())
    assert outcome.status == "failed"
    run = store[outcome.run_id]
    assert run.status == "failed"
    assert run.api_requests == 2
    assert run.error_summary == "ApiFootballUnavailable: API-Football /fixtures returned HTTP 503"


def test_unexpected_errors_store_only_the_type(store, factories, temp_job):
    session_factory, lock_factory = factories

    def job(_ctx):
        raise RuntimeError("postgresql://user:secret@host/db")

    temp_job("test-crash", job)
    outcome = run_job("test-crash", session_factory=session_factory, lock_factory=lock_factory())
    assert store[outcome.run_id].error_summary == "RuntimeError"


def test_overlapping_run_is_skipped_without_running_the_job(store, factories, temp_job):
    session_factory, lock_factory = factories
    calls = []
    temp_job("test-lock", calls.append)
    outcome = run_job(
        "test-lock", session_factory=session_factory, lock_factory=lock_factory(False)
    )
    assert outcome.status == "skipped"
    assert calls == []
    assert store[outcome.run_id].status == "skipped"


def test_unknown_job_is_rejected():
    with pytest.raises(KeyError):
        run_job("does-not-exist")


def test_advisory_lock_key_is_stable_signed_64_bit():
    key = advisory_lock_key("fixtures")
    assert key == advisory_lock_key("fixtures")
    assert key != advisory_lock_key("standings")
    assert -(2**63) <= key < 2**63


def test_cli_lists_jobs_and_rejects_unknown(capsys, temp_job):
    temp_job("test-listed", lambda ctx: None, description="for the CLI test")
    assert cli.main(["--list"]) == 0
    assert "test-listed\tfor the CLI test" in capsys.readouterr().out
    assert cli.main(["nope"]) == 2


def test_cli_maps_outcome_to_exit_code(monkeypatch, temp_job):
    temp_job("test-cli", lambda ctx: None)
    monkeypatch.setattr(
        cli,
        "run_job",
        lambda name, params: type(
            "O",
            (),
            {
                "job": name,
                "status": "skipped",
                "run_id": 1,
                "api_requests": 0,
                "error_summary": "locked",
            },
        )(),
    )
    assert cli.main(["test-cli", "season=2026"]) == 3


def test_scheduler_starts_only_when_enabled(monkeypatch, temp_job):
    temp_job("test-scheduled", lambda ctx: None, schedule={"trigger": "interval", "minutes": 30})
    temp_job("test-manual", lambda ctx: None)
    monkeypatch.setattr(
        scheduler, "settings", Settings(scheduler_enabled=False, news_scheduler_enabled=False)
    )
    assert scheduler.start_scheduler() is None

    built = scheduler.build_scheduler()
    ids = [job.id for job in built.get_jobs()]
    assert "test-scheduled" in ids and "test-manual" not in ids
    # Chat 03 jobs: manual-only alias reload stays out of the schedule.
    assert {"reference", "fixtures", "fixtures_live", "news"} <= set(ids)
    assert "team_aliases" not in ids
    job = built.get_job("test-scheduled")
    assert job.max_instances == 1
    assert job.coalesce is True

    news = scheduler.build_scheduler(news_only=True).get_jobs()
    # Per-competition refresh (2026-12-03): an hourly check; the job decides which queries
    # are due, so a startup catch-up sends at most one request per query.
    # The expiry clean-up runs apart from collection, also on a news-only worker.
    assert [(job.id, str(job.trigger)) for job in news] == [
        ("news", "cron[minute='0']"),
        ("news_expire", "cron[minute='30']"),
    ]


def test_news_catch_up_runs_after_a_missed_hour():
    from datetime import UTC, datetime

    from apscheduler.schedulers.background import BackgroundScheduler

    from app.sync.news import NEWS_SCHEDULE

    now = datetime(2026, 12, 2, 5, 30, tzinfo=UTC)
    for last, overdue in [
        (datetime(2026, 12, 2, 3, 0, 5, tzinfo=UTC), True),
        (datetime(2026, 12, 2, 5, 0, 5, tzinfo=UTC), False),
    ]:
        built = BackgroundScheduler(timezone="UTC")
        built.add_job(lambda: None, id="news", **NEWS_SCHEDULE)
        moved = scheduler.catch_up_overdue(built, {"news": last}, now)
        assert moved == (["news"] if overdue else [])


def test_startup_catch_up_moves_only_overdue_collection_jobs(temp_job):
    from datetime import UTC, datetime, timedelta

    from apscheduler.schedulers.background import BackgroundScheduler

    now = datetime(2026, 11, 16, 2, 30, tzinfo=UTC)  # Mon 11:30 KST
    built = BackgroundScheduler(timezone="UTC")
    for job_id, trigger in {
        "stale-interval": {"trigger": "interval", "minutes": 30},
        "fresh-interval": {"trigger": "interval", "minutes": 30},
        "stale-cron": {"trigger": "cron", "minute": 0},
        "fresh-cron": {"trigger": "cron", "minute": 0},
        "never-ran": {"trigger": "cron", "hour": 19, "minute": 0},
        "short-poll": {"trigger": "interval", "seconds": 60},
        "top5_weekly": {"trigger": "cron", "day_of_week": "mon", "hour": 15, "minute": 0},
    }.items():
        built.add_job(lambda: None, id=job_id, **trigger)
    last = {
        "stale-interval": now - timedelta(days=5),
        "fresh-interval": now - timedelta(minutes=10),
        "stale-cron": now - timedelta(hours=2),
        "fresh-cron": now - timedelta(minutes=20),  # 02:10 UTC, next is 03:00
        "short-poll": now - timedelta(days=5),
        "top5_weekly": now - timedelta(days=7),
    }
    moved = scheduler.catch_up_overdue(built, last, now)
    assert moved == ["stale-interval", "stale-cron", "never-ran"]
    times = [built.get_job(job_id).next_run_time for job_id in moved]
    assert times == [now, now + scheduler.CATCH_UP_STAGGER, now + 2 * scheduler.CATCH_UP_STAGGER]
    # Not moved: fresh jobs, short polls and the fixed TOP 5 slots (see the list above).


def _row(store, run_id, job, status, heartbeat=STALE, started=None):
    store[run_id] = SyncRun(
        id=run_id,
        job=job,
        params={},
        status=status,
        heartbeat_at=heartbeat,
        started_at=started or (heartbeat or STALE),
    )
    return store[run_id]


def _locks(held: set[str], taken: list[str]):
    @contextmanager
    def lock(job):
        taken.append(job)
        yield job not in held

    return lock


def _recover(session_factory, held=(), taken=None):
    return recover_interrupted_runs(
        session_factory=session_factory,
        lock_factory=_locks(set(held), [] if taken is None else taken),
    )


def _sql(statement) -> str:
    return str(statement.compile(compile_kwargs={"literal_binds": True}))


# --- clean-up -------------------------------------------------------------------------


def test_stopped_run_is_marked_failed_once(store, factories):
    # Process gone: lock free and heartbeat expired -> failed, and only once.
    session_factory, _ = factories
    stale = _row(store, 1, "fixtures", "running")
    taken: list[str] = []

    assert _recover(session_factory, taken=taken) == [1]
    assert stale.status == "failed"
    assert stale.finished_at == NOW
    assert stale.error_summary == INTERRUPTED_SUMMARY
    assert taken == ["fixtures"]
    assert _recover(session_factory) == []


def test_running_row_whose_lock_is_held_is_kept(store, factories):
    session_factory, _ = factories
    live = _row(store, 1, "news", "running")
    stale = _row(store, 2, "fixtures", "running")

    assert _recover(session_factory, held={"news"}) == [2]
    assert (live.status, live.finished_at, live.error_summary) == ("running", None, None)
    assert stale.status == "failed"


def test_heartbeat_refreshed_before_the_row_lock_is_kept(store, factories):
    # Listed as expired, refreshed while the clean-up waited for the row lock.
    session_factory, _ = factories
    row = _row(store, 1, "fixtures", "running")
    FakeSession.on_row_lock = lambda: setattr(row, "heartbeat_at", NOW)

    assert _recover(session_factory) == []
    assert row.status == "running"


def test_judgement_uses_the_database_clock_not_the_host_clock(store, factories, monkeypatch):
    # Codex: a host clock 601 s ahead closed a row refreshed a moment ago.
    session_factory, _ = factories
    row = _row(store, 1, "fixtures", "running", heartbeat=NOW - timedelta(seconds=30))

    class AheadClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW + timedelta(seconds=601)

    monkeypatch.setattr(runner, "datetime", AheadClock, raising=False)
    assert _recover(session_factory) == []
    assert row.status == "running"


def test_rows_written_before_the_heartbeat_column_use_their_start(store, factories):
    session_factory, _ = factories
    old = _row(store, 1, "fixtures", "running", heartbeat=None, started=STALE)
    recent = _row(store, 2, "standings", "running", heartbeat=None, started=FRESH)

    assert _recover(session_factory) == [1]
    assert (old.status, recent.status) == ("failed", "running")


def test_rows_in_other_states_are_untouched(store, factories):
    session_factory, _ = factories
    done = {
        status: _row(store, i, "fixtures", status)
        for i, status in enumerate(("succeeded", "failed", "skipped"), start=1)
    }
    for row in done.values():
        row.error_summary = "kept"
    taken: list[str] = []
    FakeSession.statements.clear()

    assert _recover(session_factory, taken=taken) == []
    assert taken == []  # no lock is even tried without a stopped row
    assert {s: (r.status, r.error_summary) for s, r in done.items()} == {
        s: (s, "kept") for s in done
    }
    sql = " ".join(_sql(st) for st in FakeSession.statements)
    assert "sync_runs.status = 'running'" in sql
    assert "coalesce(sync_runs.heartbeat_at, sync_runs.started_at) <" in sql
    assert "statement_timeout = '10s'" in sql
    assert "clock_timestamp()" in sql


def test_one_lock_per_job_covers_its_several_stale_rows(store, factories):
    session_factory, _ = factories
    _row(store, 1, "fixtures", "running")
    _row(store, 2, "fixtures", "running")
    taken: list[str] = []

    assert _recover(session_factory, taken=taken) == [1, 2]
    assert taken == ["fixtures"]


def test_partial_failure_reports_what_was_already_committed(store):
    _row(store, 1, "fixtures", "running")
    _row(store, 2, "standings", "running")

    class Failing(FakeSession):
        def commit(self):
            if self.store[2].status == "failed":
                raise ConnectionError("lost")

    with pytest.raises(RecoveryIncomplete) as caught:
        _recover(lambda: Failing(store))
    assert caught.value.recovered == [1]
    assert isinstance(caught.value.__cause__, ConnectionError)


def test_setup_failure_is_reported_as_incomplete(monkeypatch):
    def broken(*_):
        raise RuntimeError("no database configured")

    monkeypatch.setattr(runner, "_defaults", broken)
    with pytest.raises(RecoveryIncomplete) as caught:
        recover_interrupted_runs()
    assert caught.value.recovered == []


# --- taking over a job ----------------------------------------------------------------


def test_run_that_lost_only_its_lock_keeps_the_job(store, factories, temp_job):
    # Codex N1 (round 1): lock connection gone, job still reporting -> not closed, not doubled.
    session_factory, lock_factory = factories
    live = _row(store, 1, "test-live", "running", heartbeat=FRESH)
    calls: list[int] = []
    temp_job("test-live", lambda ctx: calls.append(1))

    assert _recover(session_factory) == []
    outcome = run_job("test-live", session_factory=session_factory, lock_factory=lock_factory())
    assert (outcome.status, outcome.error_summary) == ("skipped", LIVE_RUN_SUMMARY)
    assert calls == []
    assert (live.status, live.error_summary) == ("running", None)


def test_late_heartbeat_during_takeover_blocks_the_new_run(store, factories, temp_job):
    # Codex N2: the old run refreshes after the row was seen expired but before the new row
    # is written. The takeover reads the rows under a row lock, so it sees the refresh.
    session_factory, lock_factory = factories
    old = _row(store, 1, "test-late", "running")
    FakeSession.on_row_lock = lambda: setattr(old, "heartbeat_at", NOW)
    calls: list[int] = []
    temp_job("test-late", lambda ctx: calls.append(1))

    outcome = run_job("test-late", session_factory=session_factory, lock_factory=lock_factory())
    assert outcome.status == "skipped"
    assert calls == []
    assert [r.status for r in store.values() if r.job == "test-late"] == ["running", "skipped"]


def test_takeover_closes_an_expired_row_before_starting(store, factories, temp_job):
    session_factory, lock_factory = factories
    old = _row(store, 1, "test-take", "running")
    temp_job("test-take", lambda ctx: None)

    outcome = run_job("test-take", session_factory=session_factory, lock_factory=lock_factory())
    assert outcome.status == "succeeded"
    assert (old.status, old.error_summary) == ("failed", INTERRUPTED_SUMMARY)


def test_final_record_never_overwrites_and_outcome_matches_the_row(store, factories, temp_job):
    # Codex reproduction: the row is closed while the job still runs; the job's own result
    # is not written over it, and the returned outcome says what the row says.
    session_factory, lock_factory = factories

    def job(ctx):
        run = next(r for r in store.values() if r.job == "test-closed")
        run.status, run.error_summary = "failed", INTERRUPTED_SUMMARY

    temp_job("test-closed", job)
    outcome = run_job("test-closed", session_factory=session_factory, lock_factory=lock_factory())
    run = next(r for r in store.values() if r.job == "test-closed")
    assert (run.status, run.error_summary) == ("failed", INTERRUPTED_SUMMARY)
    assert (outcome.status, outcome.error_summary) == ("failed", INTERRUPTED_SUMMARY)


# --- the running job's heartbeat and fence ---------------------------------------------


def test_heartbeat_is_refreshed_until_the_job_returns(store, factories, temp_job, monkeypatch):
    monkeypatch.setattr(runner, "HEARTBEAT_INTERVAL", timedelta(milliseconds=20))
    FakeSession.clock = None  # the database clock moves
    session_factory, lock_factory = factories
    seen: list[datetime] = []

    def job(ctx):
        run = next(r for r in store.values() if r.job == "test-beat")
        first = run.heartbeat_at
        time.sleep(0.15)
        seen.extend([first, run.heartbeat_at])

    temp_job("test-beat", job)
    outcome = run_job("test-beat", session_factory=session_factory, lock_factory=lock_factory())
    assert outcome.status == "succeeded"
    assert seen[1] > seen[0]
    assert not [t for t in threading.enumerate() if t.name.startswith("sync-heartbeat-")]


def test_run_whose_row_was_closed_stops_before_saving(store, factories, temp_job, monkeypatch):
    # Taken over: the heartbeat sees the row closed, the job's next commit is refused.
    monkeypatch.setattr(runner, "HEARTBEAT_INTERVAL", timedelta(milliseconds=10))
    session_factory, lock_factory = factories
    real = Session(create_engine("sqlite://"))
    seen: list[str] = []

    def job(ctx):
        run = next(r for r in store.values() if r.job == "test-fence")
        run.status = "failed"  # closed by another process
        time.sleep(0.1)
        guarded = runner._guard_session(real, ctx.guard)
        with pytest.raises(OwnershipLost):
            guarded.commit()
        with pytest.raises(OwnershipLost):
            ctx.guarded_sessions(lambda: Session(create_engine("sqlite://")))().commit()
        seen.append("refused")
        ctx.guard()

    temp_job("test-fence", job)
    outcome = run_job("test-fence", session_factory=session_factory, lock_factory=lock_factory())
    assert seen == ["refused"]
    assert outcome.status == "failed"  # the row's own state, closed elsewhere


def test_run_that_cannot_refresh_fences_itself(monkeypatch):
    monkeypatch.setattr(runner, "SELF_FENCE_AFTER", timedelta(milliseconds=20))
    owner = runner._Ownership(lambda: FakeSession({}), 1)
    owner.ensure()  # fresh: allowed
    time.sleep(0.05)
    with pytest.raises(OwnershipLost, match="heartbeat not refreshed"):
        owner.ensure()


def test_delayed_heartbeat_reply_does_not_extend_the_lease(store, monkeypatch):
    row = _row(store, 1, "fixtures", "running", heartbeat=FRESH)
    elapsed = [0.0]
    monkeypatch.setattr(runner, "time", SimpleNamespace(monotonic=lambda: elapsed[0]))

    class DelayedReply(FakeSession):
        def commit(self):
            elapsed[0] = 601.0

    owner = runner._Ownership(lambda: DelayedReply(store), 1)
    iterations = iter((False, True))
    owner._stop = SimpleNamespace(wait=lambda timeout: next(iterations))
    owner._loop()

    assert row.heartbeat_at == NOW
    with pytest.raises(OwnershipLost, match="heartbeat not refreshed"):
        owner.ensure()


def test_job_write_checks_and_locks_the_owner_row_before_commit():
    connection = MagicMock(spec=Connection)
    connection.execute.return_value.one_or_none.return_value = ("failed", NOW)
    owner = runner._Ownership(lambda: FakeSession({}), 1)
    with pytest.raises(OwnershipLost, match="closed"):
        owner.guard_write(connection)
    assert "FOR UPDATE" in str(connection.execute.call_args.args[0])


def test_api_football_sends_nothing_once_ownership_is_lost():
    sent: list[str] = []
    transport = httpx.MockTransport(lambda request: sent.append(str(request.url)) or None)
    ctx = JobContext(session=None, params={}, job="fixtures", guard=_lost)  # type: ignore[arg-type]
    client = ctx.api_football(api_key=SecretStr("k"), quota=object(), transport=transport)
    assert isinstance(client, ApiFootballClient)
    with pytest.raises(OwnershipLost):
        client.get("/status")
    assert sent == []
    assert client.request_count == 0
    with pytest.raises(OwnershipLost):
        client.provider_usage()
    assert sent == []


def _lost() -> None:
    raise OwnershipLost("run 1: row closed by another process; stopped before saving")


# --- the job lock connection ------------------------------------------------------------


class _FakeConnection:
    def __init__(self, fail_on=(), unlock_answer=True):
        self.fail_on = set(fail_on)
        self.unlock_answer = unlock_answer
        self.invalidated = False
        self.calls: list[str] = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, statement, _params=None):
        sql = str(statement)
        name = (
            "timeout" if "statement_timeout" in sql else ("unlock" if "unlock" in sql else "lock")
        )
        self.calls.append(name)
        if name in self.fail_on:
            raise ConnectionError(name)
        answer = self.unlock_answer if name == "unlock" else True
        return type("R", (), {"scalar": lambda _self: answer})()

    def commit(self):
        if "commit-after-lock" in self.fail_on and self.calls[-1] == "lock":
            raise ConnectionError("commit")

    def invalidate(self):
        self.invalidated = True


def _engine(connection):
    return type("E", (), {"connect": lambda _self: connection})()


def test_lock_connection_is_reused_only_when_released():
    connection = _FakeConnection()
    with pg_advisory_lock(_engine(connection))("fixtures") as acquired:
        assert acquired
    assert connection.calls == ["timeout", "lock", "timeout", "unlock"]
    assert not connection.invalidated


def test_admission_joins_the_same_uncommitted_connection_that_holds_the_lock():
    connection = MagicMock(spec=Connection)
    connection.__enter__.return_value = connection
    connection.invalidated = False
    connection.execute.return_value.scalar.return_value = True
    with runner._job_lock(_engine(connection))("fixtures") as acquired:
        assert acquired is connection
        connection.commit.assert_not_called()
        with runner._record_session(lambda: pytest.fail("separate session"), acquired) as session:
            assert session.get_bind() is connection
            assert session.join_transaction_mode == "control_fully"
    connection.commit.assert_called_once()  # unlock only in this test


@pytest.mark.parametrize(
    "case",
    ["unlock fails", "unlock answers false", "lock answer lost"],
)
def test_lock_connection_is_dropped_when_its_state_is_not_known_free(case):
    connection = _FakeConnection(
        fail_on={"unlock"}
        if case == "unlock fails"
        else {"lock"}
        if case == "lock answer lost"
        else (),
        unlock_answer=case != "unlock answers false",
    )
    if case == "lock answer lost":
        with pytest.raises(ConnectionError):
            with pg_advisory_lock(_engine(connection))("fixtures"):
                pass
    else:
        with pg_advisory_lock(_engine(connection))("fixtures"):
            pass
    assert connection.invalidated


def test_lock_taken_before_a_failed_commit_is_still_released():
    connection = _FakeConnection(fail_on={"commit-after-lock"})
    with pytest.raises(ConnectionError):
        with pg_advisory_lock(_engine(connection))("fixtures"):
            pass
    assert connection.calls[-1] == "unlock"
    assert not connection.invalidated


# --- scheduler start-up -----------------------------------------------------------------


class _FakeScheduler:
    def __init__(self, events):
        self.events = events

    def start(self):
        self.events.append("start")

    def get_jobs(self):
        return []

    def add_job(self, func, trigger, **kwargs):
        self.events.append(f"add:{kwargs['id']}")


@pytest.mark.parametrize("outcome", ["none", "some", "partial"])
def test_startup_recovery_runs_first_logs_its_result_and_never_blocks(monkeypatch, capsys, outcome):
    events: list[str] = []

    def recover():
        events.append("recover")
        if outcome == "partial":
            raise RecoveryIncomplete([7]) from ConnectionError("database unavailable")
        return [] if outcome == "none" else [3, 4]

    monkeypatch.setattr(scheduler, "settings", Settings(scheduler_enabled=True))
    monkeypatch.setattr(scheduler, "recover_interrupted_runs", recover)
    monkeypatch.setattr(scheduler, "build_scheduler", lambda **_: _FakeScheduler(events))
    monkeypatch.setattr(scheduler, "last_successful_runs", dict)

    started = scheduler.start_scheduler()

    assert isinstance(started, _FakeScheduler)
    assert events == [
        "recover",
        "start",
        f"add:{scheduler.RECOVERY_JOB_ID}",
        f"add:{scheduler.REVIEW_NOTICES_JOB_ID}",
    ]
    journal = capsys.readouterr().err
    expected = {
        "none": "INFO app.sync.scheduler: Startup run recovery: 0 interrupted run(s) marked failed",
        "some": "Startup run recovery: 2 interrupted run(s) marked failed (3, 4)",
        "partial": "WARNING app.sync.scheduler: Startup run recovery failed after 1 run(s) "
        "marked failed (7): ConnectionError",
    }[outcome]
    assert journal.count(expected) == 1
    assert journal.count("Sync scheduler started with 0 job(s)") == 1


def test_diagnostics_reach_the_journal_once_even_with_a_root_handler(monkeypatch, capsys):
    import logging
    import sys

    root_lines: list[str] = []

    class Root(logging.Handler):
        def emit(self, record):
            root_lines.append(record.getMessage())

    root = Root()
    logging.getLogger().addHandler(root)
    try:
        monkeypatch.setattr(scheduler, "recover_interrupted_runs", lambda: [])
        scheduler._show_scheduler_diagnostics()
        scheduler._show_scheduler_diagnostics()  # idempotent: still one handler
        scheduler.recover_and_report("Startup")
    finally:
        logging.getLogger().removeHandler(root)
    assert capsys.readouterr().err.count("Startup run recovery: 0") == 1
    assert root_lines == []
    assert sys.stderr is not None


def test_periodic_recovery_logs_only_when_it_closes_something(monkeypatch, capsys):
    monkeypatch.setattr(scheduler, "recover_interrupted_runs", lambda: [])
    scheduler._show_scheduler_diagnostics()
    assert scheduler.recover_and_report("Periodic") == []
    assert "run recovery" not in capsys.readouterr().err
    monkeypatch.setattr(scheduler, "recover_interrupted_runs", lambda: [9])
    assert scheduler.recover_and_report("Periodic") == [9]
    journal = capsys.readouterr().err
    assert "Periodic run recovery: 1 interrupted run(s) marked failed (9)" in journal
