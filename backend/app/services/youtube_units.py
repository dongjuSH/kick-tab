"""One YouTube quota for every caller (Codex 교차 검증 N4, 2026-12-14).

The provider's daily quota resets at midnight Pacific time. Every request reserves its unit
here before it is sent: an atomic UPDATE on `youtube_units` (one row per Pacific day) in its
own committed transaction, so a crash after sending, a run crossing midnight or a rolled-back
job never loses a unit, and the hourly job, `video_admin`, `video_trial` and the backfill all
share one count. A reservation that would pass the limit is refused (DailyUnitsReached) and
counted in `refused` — committed before the exception (Codex R4); `used` is what was actually
reserved (sent or about to be).

The day is taken before the row lock: a reservation that waited past Pacific midnight is
made again on the new day (the old day keeps its unit too — counting twice is the safe side).
Switching from the code before this table: the old code counted per run only, so the first
day of this table starts at 0; the deploy is made after Pacific midnight (17:00 KST in winter,
16:00 in summer) and before that day's first hourly run (:43), so no old run shares its day.
"""

from collections.abc import Callable
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import Engine, text

from app.config import settings

PACIFIC = ZoneInfo("America/Los_Angeles")

_RESERVE = """
    INSERT INTO {t} AS u (day, used, refused, updated_at)
    VALUES (:day, :units, 0, now())
    ON CONFLICT (day) DO UPDATE
       SET used = u.used + EXCLUDED.used, updated_at = now()
     WHERE u.used + EXCLUDED.used <= :limit
    RETURNING used
"""
_REFUSED = """
    INSERT INTO {t} AS u (day, used, refused, updated_at)
    VALUES (:day, 0, :units, now())
    ON CONFLICT (day) DO UPDATE
       SET refused = u.refused + EXCLUDED.refused, updated_at = now()
"""


class DailyUnitsReached(Exception):
    pass


def pacific_day(now: datetime) -> date:
    return now.astimezone(PACIFIC).date()


class UnitBudget:
    """`reserve(units)` before every request. `limit` is this caller's stop line within the
    shared day (the backfill uses a lower one than the hourly job)."""

    def __init__(
        self,
        engine: Engine | None = None,
        limit: int | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        table: str = "youtube_units",  # tests point it at a throw-away schema
    ) -> None:
        self._reserve_sql = text(_RESERVE.format(t=table))
        self._refused_sql = text(_REFUSED.format(t=table))
        self._used_sql = text(f"SELECT used FROM {table} WHERE day = :day")
        self._engine = engine
        self.limit = settings.youtube_daily_unit_limit if limit is None else limit
        self._clock = clock
        self.reserved = 0
        self._day: date | None = None

    def _engine_or_default(self) -> Engine:
        if self._engine is None:
            from app.db.session import get_engine

            self._engine = get_engine()
        return self._engine

    def _reserve_on(self, day: date, units: int) -> bool:
        params = {"day": day, "units": units, "limit": self.limit}
        with self._engine_or_default().begin() as conn:
            if units <= self.limit and conn.execute(self._reserve_sql, params).first():
                return True
            conn.execute(self._refused_sql, params)
        return False  # the refusal is committed before anyone raises

    def reserve(self, units: int) -> None:
        day = pacific_day(self._clock())
        while True:
            if not self._reserve_on(day, units):
                raise DailyUnitsReached(f"daily unit limit {self.limit} reached ({day}, Pacific)")
            self.reserved += units
            now_day = pacific_day(self._clock())
            if now_day == day:
                self._day = day
                return
            day = now_day  # waited past midnight: the request goes out on the new day

    def confirm_day(self) -> None:
        """Right before sending, after the ownership check (Codex S6): a request whose unit was
        reserved before Pacific midnight is counted on the new day too."""
        if self._day is not None and pacific_day(self._clock()) != self._day:
            self.reserve(1)

    def used(self, now: datetime | None = None) -> int:
        day = pacific_day(now or self._clock())
        with self._engine_or_default().connect() as conn:
            value = conn.execute(self._used_sql, {"day": day}).scalar()
        return int(value or 0)
