"""Shared API-Football budget and send pace (10 SEO A, Codex 설계 검토 2026-12-04).

Every request reserves one unit of the day's budget and one send slot before it leaves, in
the database every process shares (server, manual runs, local runs), so neither resets when
a process starts. Priorities, highest first:

- live:      fixtures_live and TOP 5, up to the whole day (`api_football_daily_budget`)
- scheduled: every other collection job, manual and `force` runs included
- view:      supplements fetched while a visitor (person or crawler) opens a page
- backfill:  filling past match records

A bucket may send only while the day's total is below its line, and `view`/`backfill` also
stop at their own cap. A cap is a ceiling, not a promise: the line can stop a bucket first.

Rules kept from the design review:
- The reservation is committed in its own short transaction before the request is sent and is
  never returned (a dead process or a failed store still counts). Retries reserve again.
- No lock is held while waiting for a slot or for the provider's answer.
- A send slot is good only until half an interval past its time: a slot whose commit answered
  late or whose sleeper woke late is dropped and a new one taken (the budget is not charged
  again), so delayed clients cannot all leave at once (Codex 검증 2026-12-04 N1 잔여).
- The day of a request is the UTC day of its slot on the database clock; the app clock is
  never compared with it (N5).
- The day is the UTC day of the database clock (the provider resets at 00:00 UTC), read again
  after the row locks are taken.
- If the budget store cannot be reached, nothing is sent (no fallback to a local counter).
- The provider's own count (limit - remaining in its headers) raises the day's total, never
  lowers it, and is applied only to the day the request was reserved in.
"""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Protocol

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.config import settings

logger = logging.getLogger(__name__)

BUCKETS = ("live", "scheduled", "view", "backfill")
LOCK_TIMEOUT = "2s"
SLOT_TRIES = 3


class QuotaDenied(Exception):
    """The budget or the send pace does not allow this request now."""


class QuotaUnavailable(Exception):
    """The shared budget could not be checked: nothing may be sent."""


@dataclass(frozen=True)
class Rule:
    stop_at: int  # the bucket sends only while the day's total is below this
    cap: int | None = None  # and while its own count is below this


def rules() -> dict[str, Rule]:
    total = settings.api_football_daily_budget
    return {
        "live": Rule(total),
        "scheduled": Rule(min(settings.api_quota_scheduled_stop, total)),
        "view": Rule(min(settings.api_quota_view_stop, total), settings.api_quota_view_cap),
        "backfill": Rule(
            min(settings.api_quota_backfill_stop, total), settings.api_quota_backfill_cap
        ),
    }


def send_interval() -> float:
    return 60.0 / settings.api_football_per_minute


def refusal(rule: Rule, total: int, own: int) -> str | None:
    """'line' or 'cap' when the bucket may not send one more request, else None."""
    if total >= rule.stop_at:
        return "line"
    if rule.cap is not None and own >= rule.cap:
        return "cap"
    return None


class Quota(Protocol):
    def take_slot(self, max_wait: float | None) -> date:
        """Wait for this request's send slot and return the slot's UTC day (database clock);
        QuotaDenied when it is further than max_wait."""

    def reserve(self, bucket: str) -> date:
        """Count one request for the bucket; returns the UTC day it counted in."""

    def observe(self, day: date, provider_limit: int, remaining: int) -> None:
        """The provider's own count for the day, from its response headers (best effort)."""

    def today(self) -> date:
        """Today's UTC day on the budget's clock."""

    def seed(self, day: date, provider_used: int) -> int:
        """Raise the day's total to the provider's count and return the stored total; raises
        QuotaUnavailable when it could not be stored (the switch must not go on)."""


class MemoryQuota:
    """The same rules in one process, for tests (never used by the running service)."""

    def __init__(
        self,
        limit: int | None = None,
        *,
        rule_set: dict[str, Rule] | None = None,
        today: Callable[[], date] = lambda: datetime.now(UTC).date(),
    ) -> None:
        self.rules = rule_set or (
            {b: Rule(limit) for b in BUCKETS} if limit is not None else rules()
        )
        self.today = today
        self.used: dict[tuple[date, str], int] = {}
        self.denied: dict[tuple[date, str, str], int] = {}
        self.slots = 0
        self._lock = threading.Lock()

    def take_slot(self, max_wait: float | None) -> date:
        with self._lock:
            self.slots += 1
            return self.today()

    def reserve(self, bucket: str) -> date:
        with self._lock:
            day = self.today()
            total = self.used.get((day, "total"), 0)
            own = self.used.get((day, bucket), 0)
            reason = refusal(self.rules[bucket], total, own)
            if reason:
                key = (day, bucket, reason)
                self.denied[key] = self.denied.get(key, 0) + 1
                raise QuotaDenied(f"API-Football {bucket} budget reached ({reason})")
            self.used[(day, "total")] = total + 1
            self.used[(day, bucket)] = own + 1
            return day

    def observe(self, day: date, provider_limit: int, remaining: int) -> None:
        with self._lock:
            if day != self.today():
                return
            key = (day, "total")
            self.used[key] = max(self.used.get(key, 0), provider_limit - remaining)

    def seed(self, day: date, provider_used: int) -> int:
        with self._lock:
            key = (day, "total")
            self.used[key] = max(self.used.get(key, 0), provider_used)
            return self.used[key]

    def total(self, day: date | None = None) -> int:
        return self.used.get((day or self.today(), "total"), 0)


class DbQuota:
    """The shared budget in Postgres (api_quota_days, api_send_pace)."""

    def __init__(
        self,
        engine_factory: Callable[[], Engine] | None = None,
        *,
        schema: str | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if engine_factory is None:
            from app.db.session import get_engine

            engine_factory = get_engine
        self._engine_factory = engine_factory
        prefix = f'"{schema}".' if schema else ""
        self._days = f"{prefix}api_quota_days"
        self._pace = f"{prefix}api_send_pace"
        self._sleep = sleep
        self._clock = clock

    def take_slot(self, max_wait: float | None) -> date:
        """The send slot is known only within the time the DB clock was read: the request may
        leave from the latest moment the slot can be (never early) until the earliest moment
        plus the grace. A slot whose window has closed, or whose clock read took longer than
        the grace, is dropped and a new one taken (Codex 검증 2026-12-04 N1 잔여). max_wait
        bounds the whole wait from this call, retries and DB answers included: it is checked
        against the absolute deadline after the DB answered, after the commit and after the
        sleep (Codex 검증 2026-12-05 N8)."""
        interval = send_interval()
        grace = interval / 2
        deadline = None if max_wait is None else self._clock() + max_wait
        for _ in range(SLOT_TRIES):
            self._check_deadline(deadline)
            earliest, latest, day = self._claim_slot(interval, grace, deadline)
            self._check_deadline(deadline)  # the commit may have answered late
            if latest < earliest or self._clock() > latest:
                continue  # unsure or already passed (slow answer): take a new slot
            wait = earliest - self._clock()
            if wait > 0:
                self._sleep(wait)  # outside the transaction: no lock is held while waiting
            self._check_deadline(deadline)  # woke up late
            if self._clock() <= latest:
                return day
            # woke up too late for this slot: take a new one
        raise QuotaUnavailable("API-Football send slot kept expiring")

    def _check_deadline(self, deadline: float | None) -> None:
        if deadline is not None and self._clock() > deadline:
            raise QuotaDenied("API-Football send slot not reached within the page's wait")

    def today(self) -> date:
        """Today's UTC day on the database clock (the day the budget counts in)."""
        try:
            with self._engine_factory().connect() as conn:
                return conn.execute(
                    text("SELECT (clock_timestamp() AT TIME ZONE 'UTC')::date")
                ).scalar_one()
        except SQLAlchemyError as exc:
            raise QuotaUnavailable(f"API-Football budget store: {type(exc).__name__}") from None

    def _claim_slot(
        self, interval: float, grace: float, deadline: float | None
    ) -> tuple[float, float, date]:
        """Book the next slot; returns the window it may be used in on this process's clock
        (earliest, latest) and the slot's UTC day on the database clock. A slot that cannot
        be reached by the deadline (counted after the DB answered) is not booked."""
        try:
            with self._engine_factory().begin() as conn:
                conn.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
                next_at = conn.execute(text(
                    f"SELECT next_at FROM {self._pace} "
                    "WHERE provider = 'api_football' FOR UPDATE"
                )).scalar_one_or_none()
                if next_at is None:
                    raise QuotaUnavailable("API-Football send pace row is missing")
                # The DB read the clock somewhere between these two moments of this process.
                before = self._clock()
                now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
                after = self._clock()
                start = max(next_at, now)
                wait = (start - now).total_seconds()
                if deadline is not None and after + wait > deadline:
                    raise QuotaDenied(f"API-Football send slot is {wait:.1f}s away")
                conn.execute(
                    text(f"UPDATE {self._pace} SET next_at = :next "
                         "WHERE provider = 'api_football'"),
                    {"next": start + timedelta(seconds=interval)},
                )
        except SQLAlchemyError as exc:
            raise QuotaUnavailable(f"API-Football budget store: {type(exc).__name__}") from None
        return after + wait, before + wait + grace, start.astimezone(UTC).date()

    def reserve(self, bucket: str) -> date:
        rule = rules()[bucket]
        try:
            for _ in range(3):
                outcome = self._reserve_once(bucket, rule)
                if outcome is not None:
                    break
            else:
                raise QuotaUnavailable("API-Football budget day kept changing")
        except SQLAlchemyError as exc:
            raise QuotaUnavailable(f"API-Football budget store: {type(exc).__name__}") from None
        day, reason = outcome
        if reason:
            raise QuotaDenied(f"API-Football {bucket} budget reached ({reason})")
        return day

    def _reserve_once(self, bucket: str, rule: Rule) -> tuple[date, str | None] | None:
        day_sql = text("SELECT (clock_timestamp() AT TIME ZONE 'UTC')::date")
        with self._engine_factory().begin() as conn:
            conn.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
            day = conn.execute(day_sql).scalar_one()
            conn.execute(
                text(f"INSERT INTO {self._days} (day, bucket) VALUES (:day, 'total'), "
                     "(:day, :bucket) ON CONFLICT DO NOTHING"),
                {"day": day, "bucket": bucket},
            )
            lock = text(f"SELECT used FROM {self._days} WHERE day = :day AND bucket = :bucket "
                        "FOR UPDATE")
            # Always 'total' first, then the bucket's own row: one lock order for everyone.
            total = conn.execute(lock, {"day": day, "bucket": "total"}).scalar_one()
            own = conn.execute(lock, {"day": day, "bucket": bucket}).scalar_one()
            if conn.execute(day_sql).scalar_one() != day:
                return None  # midnight passed while waiting for the locks: ask the new day
            reason = refusal(rule, total, own)
            if reason:
                column = "denied_cap" if reason == "cap" else "denied_line"
                conn.execute(
                    text(f"UPDATE {self._days} SET {column} = {column} + 1, "
                         "first_denied_at = COALESCE(first_denied_at, clock_timestamp()), "
                         "updated_at = clock_timestamp() WHERE day = :day AND bucket = :bucket"),
                    {"day": day, "bucket": bucket},
                )
            else:
                conn.execute(
                    text(f"UPDATE {self._days} SET used = used + 1, "
                         "updated_at = clock_timestamp() "
                         "WHERE day = :day AND bucket IN ('total', :bucket)"),
                    {"day": day, "bucket": bucket},
                )
            return day, reason

    def observe(self, day: date, provider_limit: int, remaining: int) -> None:
        provider_used = provider_limit - remaining
        if provider_used < 0:
            return
        try:
            with self._engine_factory().begin() as conn:
                conn.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
                today = conn.execute(
                    text("SELECT (clock_timestamp() AT TIME ZONE 'UTC')::date")
                ).scalar_one()
                if today != day:
                    return  # a late answer: the provider counted it in a day we cannot tell
                conn.execute(
                    text(f"INSERT INTO {self._days} (day, bucket) VALUES (:day, 'total') "
                         "ON CONFLICT DO NOTHING"),
                    {"day": day},
                )
                conn.execute(
                    text(f"UPDATE {self._days} SET used = GREATEST(used, :n), "
                         "provider_used = GREATEST(COALESCE(provider_used, 0), :n), "
                         "updated_at = clock_timestamp() "
                         "WHERE day = :day AND bucket = 'total'"),
                    {"day": day, "n": provider_used},
                )
        except SQLAlchemyError as exc:
            # The reservation already counted this request; a missed raise is logged only.
            logger.warning("API-Football provider count not stored: %s", type(exc).__name__)

    def seed(self, day: date, provider_used: int) -> int:
        try:
            with self._engine_factory().begin() as conn:
                conn.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
                conn.execute(
                    text(f"INSERT INTO {self._days} (day, bucket) VALUES (:day, 'total') "
                         "ON CONFLICT DO NOTHING"),
                    {"day": day},
                )
                return conn.execute(
                    text(f"UPDATE {self._days} SET used = GREATEST(used, :n), "
                         "provider_used = GREATEST(COALESCE(provider_used, 0), :n), "
                         "updated_at = clock_timestamp() "
                         "WHERE day = :day AND bucket = 'total' RETURNING used"),
                    {"day": day, "n": provider_used},
                ).scalar_one()
        except SQLAlchemyError as exc:
            raise QuotaUnavailable(f"API-Football budget seed: {type(exc).__name__}") from None


_default: Quota | None = None
_default_lock = threading.Lock()


def default_quota() -> Quota:
    """The shared budget of this process (tests replace it with a MemoryQuota)."""
    global _default
    with _default_lock:
        if _default is None:
            _default = DbQuota()
        return _default
