"""The shared API-Football budget on Postgres (10 SEO A), in a schema of its own.

The budget commits in its own transactions, so a rolled-back test transaction would not undo
it: these tests create a throw-away schema, point DbQuota at it, and drop it afterwards. The
shared public tables are never read or written (checked below).
"""

import os
import threading
import time
import uuid

import pytest
from sqlalchemy import text

from app.config import settings
from app.providers.api_quota import DbQuota, QuotaDenied, QuotaUnavailable

pytestmark = pytest.mark.skipif(
    os.environ.get("KICKTAB_DB_TESTS") != "1",
    reason="opt-in: set KICKTAB_DB_TESTS=1 (uses a throw-away schema on the dev database)",
)

DDL = """
CREATE TABLE {s}.api_quota_days (
    day date NOT NULL, bucket text NOT NULL,
    used integer NOT NULL DEFAULT 0, denied_cap integer NOT NULL DEFAULT 0,
    denied_line integer NOT NULL DEFAULT 0, first_denied_at timestamptz,
    provider_used integer, updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (bucket IN ('total', 'live', 'scheduled', 'view', 'backfill')),
    CHECK (used >= 0 AND denied_cap >= 0 AND denied_line >= 0),
    PRIMARY KEY (day, bucket));
CREATE TABLE {s}.api_send_pace (provider text PRIMARY KEY, next_at timestamptz NOT NULL);
INSERT INTO {s}.api_send_pace VALUES ('api_football', now());
"""


def _public_rows(conn) -> int | None:
    if conn.execute(text("SELECT to_regclass('public.api_quota_days')")).scalar() is None:
        return None
    return conn.execute(text("SELECT count(*) FROM public.api_quota_days")).scalar()


@pytest.fixture
def schema():
    from app.db.session import get_engine

    engine = get_engine()
    name = f"quota_test_{uuid.uuid4().hex[:10]}"
    with engine.begin() as conn:
        before = _public_rows(conn)
        conn.execute(text(f'CREATE SCHEMA "{name}"'))
        for statement in DDL.format(s=f'"{name}"').split(";"):
            if statement.strip():
                conn.execute(text(statement))
    try:
        yield name
    finally:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{name}" CASCADE'))
            assert _public_rows(conn) == before  # the shared table was not touched


def _rows(schema: str) -> dict[str, tuple[int, int, int]]:
    from app.db.session import get_engine

    with get_engine().connect() as conn:
        return {r.bucket: (r.used, r.denied_line, r.denied_cap) for r in conn.execute(text(
            f'SELECT bucket, used, denied_line, denied_cap FROM "{schema}".api_quota_days'))}


def _run(workers: int, each: int, task) -> None:
    threads = [threading.Thread(target=lambda: [task() for _ in range(each)])
               for _ in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


def test_concurrent_reservations_never_pass_the_line(schema, monkeypatch):
    monkeypatch.setattr(settings, "api_football_daily_budget", 30)
    monkeypatch.setattr(settings, "api_quota_view_stop", 30)
    monkeypatch.setattr(settings, "api_quota_view_cap", 12)
    quota = DbQuota(schema=schema)
    outcome = {"ok": 0, "denied": 0}
    guard = threading.Lock()

    def take(bucket):
        def once():
            try:
                quota.reserve(bucket)
                key = "ok"
            except QuotaDenied:
                key = "denied"
            with guard:
                outcome[key] += 1
        return once

    _run(6, 5, take("view"))  # 30 tries, 12 allowed by the view cap
    _run(6, 5, take("live"))  # 30 tries, 18 left below the line of 30
    rows = _rows(schema)
    assert rows["view"] == (12, 0, 18)
    assert rows["live"] == (18, 12, 0)
    assert rows["total"][0] == 30 and outcome == {"ok": 30, "denied": 30}


def test_send_slots_are_spaced_across_threads(schema, monkeypatch):
    monkeypatch.setattr(settings, "api_football_per_minute", 600)  # one slot per 0.1 s
    quota = DbQuota(schema=schema)
    sent: list[float] = []
    guard = threading.Lock()

    def slot():
        quota.take_slot(None)
        with guard:
            sent.append(time.monotonic())

    _run(4, 3, slot)
    sent.sort()
    gaps = [b - a for a, b in zip(sent, sent[1:], strict=False)]
    assert len(sent) == 12 and min(gaps) > 0.06  # 0.1 s apart, less the timing noise


def test_a_page_does_not_wait_for_a_far_slot_and_takes_none(schema, monkeypatch):
    monkeypatch.setattr(settings, "api_football_per_minute", 6)  # one slot per 10 s
    quota = DbQuota(schema=schema)
    quota.take_slot(None)
    with pytest.raises(QuotaDenied):
        quota.take_slot(3.0)
    with pytest.raises(QuotaDenied):
        quota.take_slot(3.0)  # the refused page did not push the next slot further away


def test_requests_leave_spaced_even_when_reserving_is_slow(schema, monkeypatch):
    """Codex N1: clients delayed on the budget lock must not reuse slots that passed; the
    real send times (not take_slot's return) are measured."""
    import random

    import httpx
    from pydantic import SecretStr

    from app.providers.api_football import ApiFootballClient

    monkeypatch.setattr(settings, "api_football_per_minute", 600)  # one slot per 0.1 s
    quota = DbQuota(schema=schema)
    slow_reserve = quota.reserve

    def reserve(bucket):
        day = slow_reserve(bucket)
        time.sleep(random.uniform(0, 0.4))  # held up as if waiting on the budget row lock
        return day

    quota.reserve = reserve
    sent: list[float] = []
    guard = threading.Lock()

    def handler(request):
        with guard:
            sent.append(time.monotonic())
        return httpx.Response(200, json={"errors": [], "results": 0, "paging": {},
                                         "response": []})

    def one():
        with ApiFootballClient(SecretStr("k"), base_url="https://api-football.test",
                               quota=quota, transport=httpx.MockTransport(handler)) as client:
            client.get("/status")

    _run(6, 2, one)
    sent.sort()
    gaps = [b - a for a, b in zip(sent, sent[1:], strict=False)]
    assert len(sent) == 12 and min(gaps) > 0.06


def test_reconcile_keeps_reservations_made_while_asking(schema):
    """Codex 설계 검토, on Postgres: 100 ours; /status reads 105 while 10 more are reserved;
    the total ends at 115 and only the total row is touched."""
    quota = DbQuota(schema=schema)
    for _ in range(100):
        day = quota.reserve("scheduled")
    before = quota.total(day)
    for _ in range(10):
        quota.reserve("scheduled")
    result = quota.reconcile(day, 105, before)
    assert (before, result.total_at_apply, result.added, result.stored) == (100, 110, 5, 115)
    assert _rows(schema)["scheduled"][0] == 110
    assert quota.reconcile(day, 50, quota.total(day)).stored == 115  # never lowered


def test_reconcile_refuses_another_day(schema):
    from datetime import date

    quota = DbQuota(schema=schema)
    with pytest.raises(QuotaUnavailable, match="day changed"):
        quota.reconcile(date(2000, 1, 1), 10, 0)
    assert _rows(schema) == {}


def test_db_now_is_utc(schema):
    from datetime import UTC

    quota = DbQuota(schema=schema)
    assert quota.db_now().tzinfo == UTC and quota.total(quota.db_now().date()) == 0


def _send_times(quota, workers: int) -> list[float]:
    import httpx
    from pydantic import SecretStr

    from app.providers.api_football import ApiFootballClient

    sent: list[float] = []
    guard = threading.Lock()
    barrier = threading.Barrier(workers)

    def handler(request):
        with guard:
            sent.append(time.monotonic())
        return httpx.Response(200, json={"errors": [], "results": 0, "paging": {},
                                         "response": []})

    def one():
        barrier.wait()
        with ApiFootballClient(SecretStr("k"), base_url="https://api-football.test",
                               quota=quota, transport=httpx.MockTransport(handler)) as client:
            client.get("/status")

    _run(workers, 1, one)
    return sorted(sent)


class SlowDb:
    """An engine stand-in that slows the send-pace transaction at the database boundary (SQL
    events and the transaction's commit), not inside DbQuota, so the same test runs against
    any version of DbQuota (Codex N6). `applied` shows that each delay really happened."""

    def __init__(self, interval: float, *, commit_until: float | None = None,
                 read_delay: float = 0.0, lock_delay: float = 0.0) -> None:
        from app.db.session import get_engine

        self.engine = get_engine()
        self.interval = interval
        self.commit_until = commit_until
        self.read_delay = read_delay
        self.lock_delay = lock_delay
        self.local = threading.local()
        self.guard = threading.Lock()
        self.applied: list[str] = []

    def __enter__(self):
        from sqlalchemy import event

        event.listen(self.engine, "before_cursor_execute", self._before)
        event.listen(self.engine, "after_cursor_execute", self._after)
        return self

    def __exit__(self, *exc):
        from sqlalchemy import event

        event.remove(self.engine, "before_cursor_execute", self._before)
        event.remove(self.engine, "after_cursor_execute", self._after)

    def __call__(self):
        return self  # used as DbQuota's engine_factory

    def connect(self):
        return self.engine.connect()

    def _before(self, conn, cursor, statement, params, context, executemany):
        if "api_send_pace SET next_at" in statement:
            self.local.next_at = params["next"]

    def _after(self, conn, cursor, statement, params, context, executemany):
        if self.lock_delay and "api_send_pace" in statement and "FOR UPDATE" in statement:
            with self.guard:
                self.applied.append("lock")
            time.sleep(self.lock_delay)  # the row lock answered late
        reads_clock = "clock_timestamp()" in statement and (
            "api_send_pace" in statement or statement.strip() == "SELECT clock_timestamp()")
        if self.read_delay and reads_clock:
            with self.guard:
                first = "read" not in self.applied
                if first:
                    self.applied.append("read")
            if first:  # only the very first clock read answers late
                time.sleep(self.read_delay)

    def begin(self):
        from contextlib import contextmanager
        from datetime import timedelta

        @contextmanager
        def transaction():
            self.local.next_at = None
            with self.engine.begin() as conn:
                yield conn
            next_at = self.local.next_at
            if self.commit_until is None or next_at is None or getattr(
                    self.local, "delayed", False):
                return
            # The commit answers late: `commit_until` minus the time left to this slot, so a
            # client that slept its whole wait again after the commit would leave at the same
            # moment as every other one.
            with self.engine.connect() as conn:
                left = conn.execute(text("SELECT EXTRACT(EPOCH FROM (:slot - clock_timestamp()))"),
                                    {"slot": next_at - timedelta(seconds=self.interval)}
                                    ).scalar_one()
            self.local.delayed = True
            with self.guard:
                self.applied.append("commit")
            time.sleep(max(0.0, self.commit_until - max(0.0, float(left))))

        return transaction()


def test_late_commit_answers_do_not_release_requests_together(schema, monkeypatch):
    """Codex N1 잔여, deterministic: each client's first slot commit answers 1.5 s minus its
    wait late, so a client sleeping its wait again after the commit would leave together
    with the others. Expired slots are taken again and the sends stay spaced."""
    monkeypatch.setattr(settings, "api_football_per_minute", 300)  # 0.2 s, grace 0.1 s
    with SlowDb(0.2, commit_until=1.5) as db:
        sent = _send_times(DbQuota(db, schema=schema), 6)
    gaps = [b - a for a, b in zip(sent, sent[1:], strict=False)]
    assert db.applied.count("commit") == 6
    assert len(sent) == 6 and min(gaps) > 0.08  # interval less the grace, less timing noise
    assert _rows(schema)["total"][0] == 6  # taking slots again charged no extra budget


def test_a_slow_clock_answer_does_not_release_requests_together(schema, monkeypatch):
    """Codex N1 잔여 (2nd), deterministic: the first DB clock read answers 0.4 s late while
    the others wait on the pace lock. The slot could have been anywhere in those 0.4 s,
    more than the grace, so it is not used; the sends stay spaced."""
    monkeypatch.setattr(settings, "api_football_per_minute", 250)  # 0.24 s, grace 0.12 s
    with SlowDb(0.24, read_delay=0.4) as db:
        sent = _send_times(DbQuota(db, schema=schema), 6)
    gaps = [b - a for a, b in zip(sent, sent[1:], strict=False)]
    assert db.applied == ["read"]
    assert len(sent) == 6 and min(gaps) > 0.09
    assert _rows(schema)["total"][0] == 6


def test_a_slow_lock_answer_counts_against_the_page_wait(schema, monkeypatch):
    """Codex N8, at the DB boundary: the pace row lock answers 1.5 s late and the slot is
    then 2.5 s away. Only 1.5 s of the page's 3 s are left, so the slot is refused at once
    and not booked (next_at unchanged)."""
    from app.db.session import get_engine
    from app.providers.api_quota import QuotaDenied as Denied

    monkeypatch.setattr(settings, "api_football_per_minute", 250)
    with get_engine().begin() as conn:
        booked = conn.execute(text(
            f'UPDATE "{schema}".api_send_pace SET next_at = clock_timestamp() + '
            "interval '4 seconds' RETURNING next_at")).scalar_one()
    started = time.monotonic()
    with SlowDb(0.24, lock_delay=1.5) as db, pytest.raises(Denied, match="away"):
        DbQuota(db, schema=schema).take_slot(3.0)
    assert db.applied == ["lock"] and time.monotonic() - started < 2.5
    with get_engine().connect() as conn:
        assert conn.execute(text(
            f'SELECT next_at FROM "{schema}".api_send_pace')).scalar_one() == booked


def test_a_slot_reports_its_own_utc_day(schema):
    """The day comes from the slot's time on the database clock (Codex N5)."""
    from app.db.session import get_engine

    with get_engine().begin() as conn:
        expected = conn.execute(text(
            f'UPDATE "{schema}".api_send_pace SET next_at = clock_timestamp() + '
            "interval '0.3 seconds' RETURNING (next_at AT TIME ZONE 'UTC')::date")).scalar_one()
    assert DbQuota(schema=schema).take_slot(None) == expected
