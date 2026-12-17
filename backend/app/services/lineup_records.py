"""Season records of lineup teams that `team_player_stats` does not cover (04, 2026-12-17).

Targets are the teams of this season's stored lineups outside the current five leagues. Their
lines go to `lineup_team_player_stats` only: nothing is added to `players` or `competitions`.
"""

import time
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock_time
from typing import Any

from sqlalchemy import Engine, delete, func, insert, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import settings
from app.core.kst import kst_date
from app.models.lineup_records import LineupRecordDay, LineupTeamStat, LineupTeamSync
from app.providers.api_football import ApiFootballBudgetExceeded
from app.providers.api_quota import Quota, QuotaDenied, QuotaUnavailable, Reconciled
from app.services.standings import IncompleteData
from app.services.team_detail import (
    TEAM_LINES_SHRINK_TOLERANCE,
    current_members,
    team_player_entries,
    team_record_lines,
)

# The provider needs time to add a match to the season records.
AFTER_FINISH = timedelta(hours=48)
# A team season the provider has nothing for is asked again this much later.
EMPTY_AGAIN = timedelta(days=30)
# Nothing is sent in the last seconds of the UTC day: the request would reach the provider in
# the next day, whose limit it was not counted in.
DAY_END_MARGIN = timedelta(seconds=5)


# ---- daily limit -------------------------------------------------------------------------


class DayEnded(ApiFootballBudgetExceeded):
    """The day a request was counted in is over before it could be sent."""


class DailyCapQuota:
    """The shared budget with this collection's own limit per UTC day in front of it. Every
    network attempt reserves one unit in a committed transaction of its own before it is
    sent, so retries, stopped runs and another run on the same day all count.

    The day returned is one both counted: when midnight passes between the two, the new day's
    own unit is taken as well, or refused (the earlier one stays spent, conservatively). The
    client then compares that day with its send slot and reserves both again if it differs.

    A slot may also be used after midnight (its grace, or a slow check before sending). The
    shared budget accepts that one request; this limit does not: `check_day`, the last thing
    before the send, refuses it. One instance belongs to one run on one thread."""

    def __init__(
        self,
        shared: Quota,
        engine: Callable[[], Engine],
        cap: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._shared, self._engine, self._cap, self._clock = shared, engine, cap, clock
        self._send_until: float | None = None  # on this process's clock

    def check_day(self) -> None:
        """Raises when the last reservation's day is over (or about to be)."""
        until, self._send_until = self._send_until, None
        if until is not None and self._clock() >= until:
            raise DayEnded("lineup records: the UTC day ended before the request was sent")

    def reserve(self, bucket: str) -> date:
        own_day = self._reserve_own(None)
        day = self._shared.reserve(bucket)
        if day != own_day:
            self._reserve_own(day)
        return day

    def _reserve_own(self, day: date | None) -> date:
        """One unit of the given day, or of the database's today."""
        try:
            with self._engine().begin() as conn:
                conn.execute(text("SET LOCAL lock_timeout = '2s'"))
                # The database read its clock at this moment or later, so this is the earliest
                # the day can end on the process's clock.
                before = self._clock()
                now = conn.execute(text("SELECT clock_timestamp()")).scalar_one()
                day = day or now.astimezone(UTC).date()
                end = datetime.combine(day + timedelta(days=1), clock_time(), UTC)
                until = before + (end - now - DAY_END_MARGIN).total_seconds()
                conn.execute(
                    text(
                        "INSERT INTO lineup_record_days (day) VALUES (:day) ON CONFLICT DO NOTHING"
                    ),
                    {"day": day},
                )
                used = conn.execute(
                    text(
                        "UPDATE lineup_record_days SET used = used + 1"
                        " WHERE day = :day AND used < :cap RETURNING used"
                    ),
                    {"day": day, "cap": self._cap},
                ).scalar_one_or_none()
        except SQLAlchemyError as exc:
            raise QuotaUnavailable(f"lineup record limit: {type(exc).__name__}") from None
        if used is None:
            raise QuotaDenied(f"lineup records reached their {self._cap} requests of the day")
        self._send_until = until
        return day

    def take_slot(self, max_wait: float | None) -> date:
        return self._shared.take_slot(max_wait)

    def db_now(self) -> datetime:
        return self._shared.db_now()

    def total(self, day: date) -> int:
        return self._shared.total(day)

    def reconcile(self, day: date, provider_used: int, before: int, **kwargs: Any) -> Reconciled:
        return self._shared.reconcile(day, provider_used, before, **kwargs)


def cap_left(session: Session, now: datetime) -> int:
    used = session.scalar(
        select(LineupRecordDay.used).where(LineupRecordDay.day == now.astimezone(UTC).date())
    )
    return max(0, settings.lineup_records_daily_limit - (used or 0))


# ---- targets -----------------------------------------------------------------------------


def target_teams(session: Session, season: int) -> dict[int, int]:
    """team id -> finished stored matches of the season, for every team of a stored lineup
    that `team_player_stats` does not cover."""
    teams = set(
        session.scalars(
            text("""
            SELECT DISTINCT (b.value -> 'team' ->> 'id')::int
            FROM fixtures f
            JOIN fixture_details d ON d.fixture_id = f.id
            CROSS JOIN LATERAL jsonb_array_elements(
                CASE jsonb_typeof(d.lineups) WHEN 'array' THEN d.lineups ELSE '[]'::jsonb END
            ) b
            WHERE f.season = :season
              AND jsonb_typeof(b.value -> 'startXI') = 'array' AND b.value -> 'startXI' <> '[]'
              AND b.value -> 'team' ->> 'id'
                  IN (CAST(f.home_team_id AS text), CAST(f.away_team_id AS text))
            """),
            {"season": season},
        )
    ) - set(current_members(session))
    finished = dict(
        session.execute(
            text("""
            SELECT team, count(*) FROM (
                SELECT home_team_id AS team FROM fixtures
                WHERE season = :season AND status = 'finished'
                UNION ALL
                SELECT away_team_id FROM fixtures
                WHERE season = :season AND status = 'finished'
            ) played GROUP BY team
            """),
            {"season": season},
        ).all()
    )
    return {team: finished.get(team, 0) for team in sorted(teams)}


def _syncs(session: Session, season: int) -> dict[int, LineupTeamSync]:
    rows = session.scalars(select(LineupTeamSync).where(LineupTeamSync.season == season))
    return {row.team_id: row for row in rows}


def unseen_finishes(session: Session, season: int, targets: Mapping[int, int]) -> list[int]:
    """Collected teams whose number of finished matches changed since the job last looked."""
    return [
        team
        for team, row in _syncs(session, season).items()
        if row.synced_at is not None and targets.get(team, row.finished_count) != row.finished_count
    ]


def note_finishes(session: Session, season: int, targets: Mapping[int, int], now: datetime) -> None:
    """Start the 48 hours of every collected team with a newly finished match: from now, when
    the job first sees it, never from its kickoff."""
    syncs = _syncs(session, season)
    for team in unseen_finishes(session, season, targets):
        row = syncs[team]
        if targets[team] > row.finished_count:
            row.new_finish_at = row.new_finish_at or now
            row.latest_finish_at = now
        row.finished_count = targets[team]


def due_teams(
    session: Session, season: int, targets: Mapping[int, int], now: datetime
) -> list[int]:
    """Teams to read now: never stored ones first (a failed one after the others), then those
    whose 48 hours have passed and empty ones after 30 days. A team that failed today waits
    for the next KST day; a run stopped half-way leaves the rest due for the next one."""
    syncs = _syncs(session, season)
    never = datetime.min.replace(tzinfo=UTC)
    due: list[tuple[int, datetime, int]] = []
    for team in targets:
        row = syncs.get(team)
        if row is None:
            due.append((0, never, team))
            continue
        if row.failed_at and kst_date(row.failed_at) == kst_date(now):
            continue
        if row.synced_at is None:
            due.append((0, row.failed_at or never, team))
        elif row.new_finish_at is not None and now - row.new_finish_at >= AFTER_FINISH:
            due.append((1, row.new_finish_at, team))
        elif row.row_count == 0 and now - row.synced_at >= EMPTY_AGAIN:
            due.append((2, row.synced_at, team))
    return [team for _, _, team in sorted(due)]


# ---- storing -----------------------------------------------------------------------------


def _kept_league(league: Mapping[str, Any]) -> bool:
    """A named competition that is not a friendly ("Friendlies Clubs", "Club Friendlies")."""
    name = league.get("name")
    return (
        type(league.get("id")) is int
        and isinstance(name, str)
        and bool(name.strip())
        and "friendl" not in name.casefold()
    )


def parse_lineup_team(
    pages: Sequence[Mapping[str, Any]], team_id: int, season: int
) -> list[dict[str, Any]]:
    """The same complete-answer check and line rules as `team_player_stats`, for every named
    competition but friendlies. One page without a player is the provider's "nothing for this
    team season", whether it is counted as page 1 of 0 or of 1; it never replaces stored lines
    (`save_lineup_team`)."""
    paging = pages[0].get("paging") or {} if len(pages) == 1 else {}
    first = type(paging.get("current")) is int and paging["current"] == 1
    total = paging.get("total")
    if first and type(total) is int and total in (0, 1) and pages[0].get("response") == []:
        return []
    if not pages or not pages[0].get("response"):
        raise IncompleteData(f"lineup team: an empty page that is not page 1 of 1: {paging}")
    found = team_record_lines(team_player_entries(pages), team_id, season, _kept_league)
    return [
        {
            "player_id": player_id,
            "league_id": league_id,
            "league_name": league["name"].strip(),
            **line,
        }
        for (player_id, league_id), (line, league) in found.items()
    ]


def _sync_row(session: Session, team_id: int, season: int) -> LineupTeamSync:
    row = session.get(LineupTeamSync, (team_id, season))
    if row is None:
        row = LineupTeamSync(team_id=team_id, season=season, finished_count=0)
        session.add(row)
    return row


def save_lineup_team(
    session: Session,
    team_id: int,
    season: int,
    lines: Sequence[Mapping[str, Any]],
    finished: int,
    now: datetime,
) -> None:
    """Replace the team's season lines. They only grow during a season: an empty answer or a
    large drop is a cut answer and keeps what is stored."""
    here = (LineupTeamStat.team_id == team_id, LineupTeamStat.season == season)
    stored = session.scalar(select(func.count()).select_from(LineupTeamStat).where(*here)) or 0
    if stored and len(lines) < stored * (1 - TEAM_LINES_SHRINK_TOLERANCE):
        raise IncompleteData(f"lineup team: {len(lines)} lines would replace {stored}")
    session.execute(delete(LineupTeamStat).where(*here))
    if lines:
        session.execute(
            insert(LineupTeamStat),
            [{**line, "team_id": team_id, "season": season, "synced_at": now} for line in lines],
        )
    row = _sync_row(session, team_id, season)
    row.synced_at, row.failed_at, row.failure = now, None, None
    row.row_count, row.finished_count = len(lines), finished
    # A match seen finished less than 48 hours ago may not be in these records yet: it keeps
    # its own 48 hours.
    latest = row.latest_finish_at
    recent = latest if latest is not None and now - latest < AFTER_FINISH else None
    row.new_finish_at = row.latest_finish_at = recent


def mark_lineup_team_failed(
    session: Session, team_id: int, season: int, now: datetime, reason: str
) -> None:
    row = _sync_row(session, team_id, season)
    row.failed_at, row.failure = now, reason[:300]
