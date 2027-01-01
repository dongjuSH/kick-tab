"""Fixture storage and read model (SCH-002, LIVE-001~004, FAV-004)."""

import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, not_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, aliased

from app.config import settings
from app.core.kst import kst_date, kst_today
from app.models.fixture import Fixture
from app.models.reference import Competition, CompetitionSeason, Team
from app.schemas.match import MatchScore, MatchSummary
from app.seed.competitions import COMPETITION_IDS
from app.services.match_status import MappedStatus, map_status
from app.services.provider_corrections import corrected_goals
from app.services.reference import (
    DetailLookup,
    add_participation,
    competition_ref,
    team_detail_lookup,
    team_ref,
    upsert_teams,
)

logger = logging.getLogger(__name__)

# Main schedule periods (SCH-002·003): match days, not calendar days.
# - Display (2026-12-06, post-launch ⑤): the last three KST dates before today with a stored
#   match, today when it has one, and every later stored match day (the rest of the season as
#   announced; the daily whole-season load brings the far part, so later-announced rounds
#   such as UEFA knockouts appear by themselves).
# - Collection: the same past days and today, but only the next 28 match days - the window the
#   hourly `fixtures` job asks the provider for and TOP 5 freshness checks against.
PAST_MATCH_DAYS = 3
COLLECTION_MATCH_DAYS = 28
# The daily whole-season load (13:00 KST) confirms the days past the collection window: a load
# older than this (one missed run plus a margin) leaves those days "not confirmed".
SEASON_LOAD_MAX_AGE = timedelta(hours=30)
# Live sync runs when a match is live or should have started within the lag (kickoff passed
# but the provider has not switched it to live yet). Not before kickoff: `/fixtures?live=`
# lists started matches only, so earlier calls would bring nothing (2026-11-22).
LIVE_LAG = timedelta(hours=3)
# A live code (D-17: breaks, SUSP and INT included) is a match in progress only this long after
# kickoff: a full match with extra time, penalties and a delay fits well inside it. Past it the
# match is stored as `unknown` ("확인 필요") and no longer followed every minute - a match left
# "Match Interrupted" for months kept the live job calling twice a minute and showed as live on
# its teams' pages (1570410, 2026-12-06). A live code with a kickoff still ahead (beyond
# LIVE_EARLY) is a broken answer and stored the same way (Codex N1). One the provider lists as
# being played right now (`/fixtures?live=`, not a SUSP/INT pause - a pause listed for months
# would loop again) is in play whatever its kickoff: a resumed match.
LIVE_MAX_AGE = timedelta(hours=6)
LIVE_EARLY = timedelta(minutes=30)
# A row confirmed in play this recently is followed whatever its kickoff (Codex N2: a resumed
# old match must not drop out the next minute), and an answer outside the in-play span (an id
# or detail read, a short SUSP/INT in the live list) keeps it live for the rest of this time
# instead of ending it (Codex N6, `_held_live_set`). Only the live list stores such a row
# as live with a new time, so following stops once the provider stops listing it as played.
LIVE_CONFIRMED = timedelta(minutes=10)
PAUSE_CODES = frozenset({"SUSP", "INT"})
# Provider codes of a break in a live match (half time, break before extra time).
LIVE_BREAKS = {"HT": "half_time", "BT": "extra_time"}


@dataclass(frozen=True)
class SchedulePeriod:
    """The common match-day set every main view shares (date bar, team view, filters)."""

    today: date
    dates: tuple[date, ...]

    @property
    def start(self) -> date | None:
        return self.dates[0] if self.dates else None

    @property
    def end(self) -> date | None:
        return self.dates[-1] if self.dates else None

    def bounds(self) -> tuple[date, date]:
        """Calendar range the period spans, always including today (collection, lookups)."""
        return min(self.start or self.today, self.today), max(self.end or self.today, self.today)


def _match_day_period(session: Session, today: date | None, ahead: int | None) -> SchedulePeriod:
    """Match days from the stored schedule of every active competition (any season): a day
    counts once however many matches it has; cancelled matches do not make a match day.
    Short announced schedules give fewer days - nothing is invented to fill the count.
    `ahead` caps the match days after today (None: all of them)."""
    today = today or kst_today()
    days = (
        select(Fixture.kickoff_date_kst)
        .join(Competition, Competition.id == Fixture.competition_id)
        .where(Competition.active, Fixture.status != "cancelled")
        .distinct()
    )
    past = session.scalars(
        days.where(Fixture.kickoff_date_kst < today)
        .order_by(Fixture.kickoff_date_kst.desc())
        .limit(PAST_MATCH_DAYS)
    ).all()
    later = days.where(Fixture.kickoff_date_kst >= today).order_by(Fixture.kickoff_date_kst)
    upcoming = session.scalars(later if ahead is None else later.limit(ahead + 1)).all()
    future = [day for day in upcoming if day > today]
    if ahead is not None:
        future = future[:ahead]
    return SchedulePeriod(
        today, (*sorted(past), *((today,) if today in upcoming else ()), *future)
    )


def schedule_period(session: Session, today: date | None = None) -> SchedulePeriod:
    """The display period every main view shares (date bar, calendar, team view, `/fixtures`
    date range): recent match days and every stored match day ahead."""
    return _match_day_period(session, today, None)


def collection_period(session: Session, today: date | None = None) -> SchedulePeriod:
    """The near window the hourly `fixtures` job collects and TOP 5 freshness checks: the
    display period cut after the next COLLECTION_MATCH_DAYS match days. The display period
    growing to the season's end never widens collection (no extra provider request)."""
    return _match_day_period(session, today, COLLECTION_MATCH_DAYS)


def _season_rows(session: Session) -> list[CompetitionSeason]:
    """Every managed season row of the active competitions."""
    return list(
        session.scalars(
            select(CompetitionSeason)
            .join(Competition, Competition.id == CompetitionSeason.competition_id)
            .where(
                Competition.active,
                CompetitionSeason.season.between(settings.first_season, settings.current_season),
            )
        )
    )


def overlaps(
    row: CompetitionSeason, start: date, end: date, stored: set[tuple[int, int]] | None = None
) -> bool:
    """The season can have matches in [start, end]. Unknown dates count for the current season,
    and for a past season whose stored matches fall in the range (`stored` = competition and
    season pairs with a stored match there, from `stored_seasons`)."""
    if row.start_date and row.end_date:
        return row.start_date <= end and start <= row.end_date
    if row.season == settings.current_season:
        return True
    return stored is not None and (row.competition_id, row.season) in stored


def stored_seasons(session: Session, start: date, end: date) -> set[tuple[int, int]]:
    """Competition seasons with a stored match on a KST date in [start, end]."""
    return {
        (cid, season)
        for cid, season in session.execute(
            select(Fixture.competition_id, Fixture.season)
            .where(Fixture.kickoff_date_kst.between(start, end))
            .distinct()
        )
    }


def _job_ok(row: CompetitionSeason) -> bool:
    return bool(
        row.fixtures_synced_at
        and (not row.fixtures_failed_at or row.fixtures_failed_at <= row.fixtures_synced_at)
    )


def collection_failed(row: CompetitionSeason) -> bool:
    """The `fixtures` job's last run for this season failed (a later success clears it)."""
    return row.fixtures_failed_at is not None and not _job_ok(row)


def _season_ok(row: CompetitionSeason) -> bool:
    return bool(
        row.season_fixtures_synced_at
        and (
            not row.season_fixtures_failed_at
            or row.season_fixtures_failed_at <= row.season_fixtures_synced_at
        )
    )


def covered(
    row: CompetitionSeason, start: date, end: date, now: datetime | None = None
) -> bool:
    """[start, end] of this competition season is confirmed. The part inside the hourly
    schedule job's window needs that job's result (a failed run is not hidden by the daily
    load); any part outside it needs the whole-season load, so a range crossing the window's
    edge needs both. A season without provider data is confirmed. With `now`, the current
    season's whole-season load must also be recent (SEASON_LOAD_MAX_AGE): the far days of the
    display period are not claimed confirmed while the daily load is late (2026-12-06)."""
    if row.availability == "no_data":
        return True
    ws, we = row.fixtures_window_start, row.fixtures_window_end
    if ws and we and ws <= end and start <= we:
        if not _job_ok(row):
            return False
        if ws <= start and end <= we:
            return True
    if not _season_ok(row):
        return False
    return (
        now is None
        or row.season != settings.current_season
        or now - row.season_fixtures_synced_at <= SEASON_LOAD_MAX_AGE
    )


def _parse_kickoff(item: dict[str, Any]) -> datetime | None:
    fixture = item.get("fixture") or {}
    if isinstance(fixture.get("timestamp"), int):
        return datetime.fromtimestamp(fixture["timestamp"], UTC)
    try:
        return datetime.fromisoformat(fixture["date"]).astimezone(UTC)
    except (KeyError, TypeError, ValueError):
        return None


def stored_status(
    short: str | None, kickoff: datetime, now: datetime, *, listed_live: bool = False
) -> MappedStatus:
    """The provider code mapped to the stored status: a live code outside the in-play span
    (LIVE_MAX_AGE after kickoff, LIVE_EARLY before it) is `unknown`, unless the provider's
    live list has the match being played right now (not paused)."""
    mapped = map_status(short)
    if mapped.status != "live":
        return mapped
    if listed_live and (short or "").strip().upper() not in PAUSE_CODES:
        return mapped
    if now - LIVE_MAX_AGE <= kickoff <= now + LIVE_EARLY:
        return mapped
    return mapped._replace(status="unknown")


def _held_live_set(stmt, demoted: set[int], now: datetime) -> dict[str, Any]:
    """Codex N6: a row in play by the last confirmation (the live list, or a live answer inside
    the in-play span) within LIVE_CONFIRMED stays live when an answer outside that span - an id
    or detail read of an old resumed match, or a short SUSP/INT pause in the live list - would
    make it `unknown`. Its `synced_at` is kept, so the hold ends LIVE_CONFIRMED after that
    confirmation and is never extended by such answers (no loop).

    Decided inside the upsert on the row as it is when written (Codex N8): a confirmation the
    live list commits between our read and our write is still seen, not overwritten."""
    if not demoted:
        return {}
    held = and_(
        stmt.excluded.id.in_(sorted(demoted)),
        Fixture.status == "live",
        Fixture.synced_at >= now - LIVE_CONFIRMED,
    )
    return {
        "status": case((held, Fixture.status), else_=stmt.excluded.status),
        "synced_at": case((held, Fixture.synced_at), else_=stmt.excluded.synced_at),
    }


def upsert_fixtures(session: Session, items: Iterable[dict[str, Any]], now: datetime) -> int:
    """Save fixtures and return the count for collection coverage checks."""
    return len(upsert_fixture_items(session, items, now))


def upsert_fixture_items(
    session: Session,
    items: Iterable[dict[str, Any]],
    now: datetime,
    *,
    listed_live: bool = False,
    only_if_scheduled: bool = False,
) -> list[dict[str, Any]]:
    """Save provider fixtures and return the exact items accepted for record storage.

    Only rows the provider returned are touched; a missing fixture is never deleted or
    marked finished (LIVE-003). A postponed match keeps its id and moves to the new date.
    A fixture naming the same team on both sides is a broken answer: it is skipped and the
    stored row stays as it was (06 개선, Codex 4차 지적).
    """
    rows: dict[int, dict[str, Any]] = {}
    accepted: dict[int, dict[str, Any]] = {}
    demoted: set[int] = set()  # live codes stored as unknown (outside the in-play span)
    teams: list[dict[str, Any]] = []
    participation: list[tuple[int, int, int]] = []
    for item in items:
        fixture = item.get("fixture") or {}
        league = item.get("league") or {}
        home = (item.get("teams") or {}).get("home") or {}
        away = (item.get("teams") or {}).get("away") or {}
        kickoff = _parse_kickoff(item)
        if (
            not fixture.get("id")
            or league.get("id") not in COMPETITION_IDS
            or not home.get("id")
            or not away.get("id")
            or kickoff is None
        ):
            continue
        if home["id"] == away["id"]:
            logger.warning("fixture %s skipped: team %s on both sides", fixture["id"], home["id"])
            continue
        status = fixture.get("status") or {}
        short = (status.get("short") or "").strip()
        mapped = stored_status(short, kickoff, now, listed_live=listed_live)
        # The last answer for an id decides, as it decides the stored row (Codex N9).
        if mapped.status == "unknown" and map_status(short).status == "live":
            demoted.add(fixture["id"])
        else:
            demoted.discard(fixture["id"])
        goals = item.get("goals") or {}
        goals_home, goals_away = corrected_goals(
            fixture["id"], goals.get("home"), goals.get("away")
        )
        venue = fixture.get("venue") or {}
        accepted[fixture["id"]] = item
        rows[fixture["id"]] = (
            {
                "id": fixture["id"],
                "competition_id": league["id"],
                "season": league.get("season") or settings.current_season,
                "round": league.get("round"),
                "kickoff_at": kickoff,
                "kickoff_date_kst": kst_date(kickoff),
                "status": mapped.status,
                "finish_type": mapped.finish_type,
                "status_short_raw": short or "?",
                "status_long_raw": status.get("long"),
                "elapsed": status.get("elapsed"),
                "home_team_id": home["id"],
                "away_team_id": away["id"],
                "goals_home": goals_home,
                "goals_away": goals_away,
                "score": item.get("score"),
                "venue_name": venue.get("name"),
                "venue_city": venue.get("city"),
                "synced_at": now,
            }
        )
        teams += [home, away]
        season = league.get("season") or settings.current_season
        participation += [(home["id"], league["id"], season), (away["id"], league["id"], season)]

    # A team new to the DB can be stored only with the provider's name: a fixture naming such
    # a team without one is left out (names are never invented) instead of failing the batch.
    named = {t["id"] for t in teams if t.get("id") and t.get("name")}
    unnamed = {tid for r in rows.values() for tid in (r["home_team_id"], r["away_team_id"])}
    unnamed -= named
    if unnamed:
        unknown = unnamed - set(session.scalars(select(Team.id).where(Team.id.in_(unnamed))))
        if unknown:
            dropped = sorted(
                fid for fid, r in rows.items()
                if r["home_team_id"] in unknown or r["away_team_id"] in unknown
            )
            for fid in dropped:
                del rows[fid]
            participation = [p for p in participation if p[0] not in unknown]
            logger.warning(
                "fixtures skipped, new teams without a name %s: %s", sorted(unknown), dropped
            )

    if not rows:
        return []
    upsert_teams(session, teams, now)
    add_participation(session, participation)
    values = list(rows.values())
    stmt = insert(Fixture).values(values)
    saved = set(session.scalars(
        stmt.on_conflict_do_update(
            index_elements=[Fixture.id],
            set_={
                **{c: getattr(stmt.excluded, c) for c in values[0] if c != "id"},
                **_held_live_set(stmt, demoted & rows.keys(), now),
            },
            # Evaluated after locking the current row: a late pre-match answer cannot
            # undo a live/final transition committed while the request was in flight.
            where=Fixture.status == "scheduled" if only_if_scheduled else None,
        ).returning(Fixture.id)
    ))
    return [accepted[fixture_id] for fixture_id in rows if fixture_id in saved]


def in_play(now: datetime):
    """A stored live row that is in progress: kickoff inside the in-play span, or confirmed by
    the live list within LIVE_CONFIRMED."""
    return (Fixture.status == "live") & or_(
        Fixture.kickoff_at.between(now - LIVE_MAX_AGE, now + LIVE_EARLY),
        Fixture.synced_at >= now - LIVE_CONFIRMED,
    )


def _followed_live(now: datetime):
    """Matches the live job follows: in progress (`in_play`: a stored live row outside it, past
    or future, is never followed for good), or due to have started."""
    return or_(
        in_play(now),
        Fixture.status.in_(("scheduled", "unknown"))
        & Fixture.kickoff_at.between(now - LIVE_LAG, now),
    )


def expire_unconfirmed_live(session: Session, now: datetime) -> int:
    """Store as `unknown` a live row the live job no longer follows: kickoff outside the
    in-play span and no live-list confirmation within LIVE_CONFIRMED. Without an external
    request - such a row gets no answer that would correct it (1570410 stayed live after its
    hold ended, 2026-12-06; Codex: a failed or missed read must not leave it live either).
    Only the status changes (score, provider code and `synced_at` stay), and the condition is
    checked on the row as updated, so a confirmation committed meanwhile is kept."""
    result = session.execute(
        update(Fixture)
        .where(
            Fixture.status == "live",
            not_(Fixture.kickoff_at.between(now - LIVE_MAX_AGE, now + LIVE_EARLY)),
            Fixture.synced_at < now - LIVE_CONFIRMED,
        )
        .values(status="unknown")
        .execution_options(synchronize_session=False)
    )
    return result.rowcount


def live_targets(session: Session, now: datetime) -> list[int]:
    """Fixtures to re-check by id: live ones and those whose kickoff passed recently."""
    return list(session.scalars(select(Fixture.id).where(_followed_live(now))))


def needs_live_sync(session: Session, now: datetime) -> bool:
    return bool(session.scalar(select(Fixture.id).where(_followed_live(now)).limit(1)))


# ---- read side ------------------------------------------------------------------------


def _score(fixture: Fixture) -> MatchScore:
    penalty = (fixture.score or {}).get("penalty") or {}
    if fixture.status in ("scheduled", "postponed", "cancelled"):
        # No result exists yet (or ever): the provider's 0-0 placeholder is not a score.
        return MatchScore(home=None, away=None, penalty_home=None, penalty_away=None)
    return MatchScore(
        home=fixture.goals_home,
        away=fixture.goals_away,
        penalty_home=penalty.get("home") if fixture.finish_type == "pen" else None,
        penalty_away=penalty.get("away") if fixture.finish_type == "pen" else None,
    )


def to_summary(
    fixture: Fixture, competition: Competition, home: Team, away: Team, lookup: DetailLookup
) -> MatchSummary:
    return MatchSummary(
        id=fixture.id,
        competition=competition_ref(competition),
        kickoff_at=fixture.kickoff_at,
        kickoff_date_kst=fixture.kickoff_date_kst,
        time_confirmed=map_status(fixture.status_short_raw).time_confirmed,
        status=fixture.status,
        finish_type=fixture.finish_type,
        elapsed=fixture.elapsed if fixture.status == "live" else None,
        live_break=LIVE_BREAKS.get(fixture.status_short_raw) if fixture.status == "live" else None,
        status_reason=fixture.status_reason,
        home=team_ref(home, lookup),
        away=team_ref(away, lookup),
        score=_score(fixture),
    )


def _summaries(session: Session, where: Sequence[Any]) -> list[tuple[Fixture, MatchSummary]]:
    home, away = aliased(Team), aliased(Team)
    rows = session.execute(
        select(Fixture, Competition, home, away)
        .join(Competition, Competition.id == Fixture.competition_id)
        .join(home, home.id == Fixture.home_team_id)
        .join(away, away.id == Fixture.away_team_id)
        .where(Competition.active, *where)
        .order_by(Fixture.kickoff_at, Competition.sort_order, Fixture.id)
    ).all()
    lookup = team_detail_lookup(session)
    return [(f, to_summary(f, c, h, a, lookup)) for f, c, h, a in rows]


def summaries_by_ids(
    session: Session, fixture_ids: Sequence[int]
) -> tuple[dict[int, MatchSummary], datetime | None]:
    """Latest summaries of given matches (TOP 5 items) and their last provider sync."""
    if not fixture_ids:
        return {}, None
    rows = _summaries(session, [Fixture.id.in_(fixture_ids)])
    updated = max((f.synced_at for f, _ in rows), default=None)
    return {f.id: s for f, s in rows}, updated


@dataclass(frozen=True)
class SyncState:
    """Freshness of the stored schedule, so 'no matches' and 'not collected' differ."""

    failed_competition_ids: list[int]
    never_synced: bool
    # Oldest last-success time among the competitions and the end of the range every
    # competition has confirmed: the "last normal check" shown while collection lags.
    checked_at: datetime | None = None
    checked_through: date | None = None
    # With a window: the competitions that can play in it, the set "every one failed" is
    # judged against (Codex 2차 N8: not the whole season's list).
    relevant_competition_ids: tuple[int, ...] = ()

    @property
    def all_failed(self) -> bool:
        """Every competition that can play in the window is unconfirmed."""
        return bool(self.relevant_competition_ids) and set(self.relevant_competition_ids) <= set(
            self.failed_competition_ids
        )

    @property
    def delayed(self) -> bool:
        """The hourly schedule job missed about two runs (scheduler or provider down)."""
        return self.checked_at is not None and datetime.now(UTC) - self.checked_at > SYNC_DELAY


# `fixtures` (collection period) runs this often (2026-12-06: hourly, was every 30 minutes).
FIXTURES_INTERVAL_MINUTES = 60
# Past two intervals and a quarter, the stored schedule is shown as delayed: one failed run
# alone does not raise the notice (was 75 minutes for the 30-minute job).
SYNC_DELAY = timedelta(minutes=FIXTURES_INTERVAL_MINUTES * 9 // 4)


def sync_state(
    session: Session, season: int | None = None, *, window: tuple[date, date] | None = None
) -> SyncState:
    """Without `window`: the current season's schedule job (TOP 5 freshness). With a window:
    every managed competition season that can play in it (a period may cross seasons, e.g. a
    super cup of the previous season), failed when its stored rows are not confirmed."""
    if window is not None:
        start, end = window
        stored = stored_seasons(session, start, end)
        seasons = _season_rows(session)
        rows = [
            row for row in seasons
            if row.availability == "available" and overlaps(row, start, end, stored)
        ]
        jobbed = [row for row in rows if row.fixtures_synced_at is not None]
        now = datetime.now(UTC)
        return SyncState(
            failed_competition_ids=sorted(
                {row.competition_id for row in rows if not covered(row, start, end, now)}
            ),
            # "Never collected" only before any success: a later failed refresh keeps the
            # stored matches visible with the failure meta (CMP-004).
            # A day outside every season is empty, not uncollected; only that empty
            # relevant set falls back to the managed seasons' collection history.
            never_synced=not any(
                row.fixtures_synced_at or row.season_fixtures_synced_at
                for row in (rows or seasons)
            ),
            checked_at=min((row.fixtures_synced_at for row in jobbed), default=None),
            checked_through=min(
                (row.fixtures_window_end for row in jobbed if row.fixtures_window_end),
                default=None,
            ),
            relevant_competition_ids=tuple(sorted({row.competition_id for row in rows})),
        )
    season = season or settings.current_season
    rows = list(session.scalars(
        select(CompetitionSeason).where(
            CompetitionSeason.season == season,
            CompetitionSeason.availability == "available",
        )
    ))
    # A failed schedule run marks the competition; one the hourly job never had to ask
    # (no match in the period, e.g. a super cup months away) relies on the season load.
    failed = [
        row.competition_id
        for row in rows
        if (row.fixtures_failed_at is not None and not _job_ok(row))
        or (row.fixtures_synced_at is None and not _season_ok(row))
    ]
    synced = [row for row in rows if row.fixtures_synced_at is not None]
    return SyncState(
        failed_competition_ids=sorted(failed),
        never_synced=not synced,
        checked_at=min((row.fixtures_synced_at for row in synced), default=None),
        checked_through=min(
            (row.fixtures_window_end for row in synced if row.fixtures_window_end), default=None
        ),
    )


def fixtures_on(session: Session, day: date) -> tuple[list[MatchSummary], datetime | None]:
    rows = _summaries(session, [Fixture.kickoff_date_kst == day])
    updated = max((f.synced_at for f, _ in rows), default=None)
    return [s for _, s in rows], updated


def fixture_availability(
    session: Session, dates: Sequence[date]
) -> list[tuple[date, list[int], list[int]]]:
    """For each match day: competitions with a stored match, and competitions whose season can
    play that day but is not confirmed (SCH-004: a filter never treats those as empty)."""
    if not dates:
        return []
    rows = [row for row in _season_rows(session) if row.availability == "available"]
    now = datetime.now(UTC)
    observed: dict[date, set[int]] = {}
    stored: dict[date, set[tuple[int, int]]] = {}
    for day, cid, season in session.execute(
        select(Fixture.kickoff_date_kst, Fixture.competition_id, Fixture.season)
        .join(Competition, Competition.id == Fixture.competition_id)
        .where(Competition.active, Fixture.kickoff_date_kst.in_(dates))
        .distinct()
    ):
        observed.setdefault(day, set()).add(cid)
        stored.setdefault(day, set()).add((cid, season))
    return [
        (
            day,
            sorted(observed.get(day, ())),
            sorted({
                row.competition_id for row in rows
                if overlaps(row, day, day, stored.get(day)) and not covered(row, day, day, now)
            }),
        )
        for day in dates
    ]


def team_schedule(
    session: Session, team_id: int, start: date, end: date
) -> tuple[Team | None, list[MatchSummary], datetime | None]:
    """Every stored match of one team in [start, end] (KST dates), by kickoff. Only the
    collected schedule is read: no provider request per date or per team."""
    team = session.get(Team, team_id)
    if team is None:
        return None, [], None
    rows = _summaries(
        session,
        [
            or_(Fixture.home_team_id == team_id, Fixture.away_team_id == team_id),
            Fixture.kickoff_date_kst.between(start, end),
        ],
    )
    updated = max((f.synced_at for f, _ in rows), default=None)
    return team, [s for _, s in rows], updated


def next_for_teams(
    session: Session, team_ids: Sequence[int], now: datetime
) -> tuple[list[Team], list[MatchSummary], datetime | None]:
    """FAV-004: per team the live match, else the nearest upcoming one; live first, then
    by kickoff; a match between two favourites appears once. Uses stored fixtures only."""
    teams = {t.id: t for t in session.scalars(select(Team).where(Team.id.in_(team_ids)))}
    rows = _summaries(
        session,
        [
            or_(Fixture.home_team_id.in_(team_ids), Fixture.away_team_id.in_(team_ids)),
            or_(
                Fixture.status == "live",
                (Fixture.status == "scheduled") & (Fixture.kickoff_at >= now - LIVE_LAG),
            ),
        ],
    )
    chosen: dict[int, tuple[Fixture, MatchSummary]] = {}
    for team_id in team_ids:
        mine = [r for r in rows if team_id in (r[0].home_team_id, r[0].away_team_id)]
        live = [r for r in mine if r[0].status == "live"]
        pick = (live or mine or [None])[0]
        if pick is not None:
            chosen[pick[0].id] = pick
    ordered = sorted(
        chosen.values(), key=lambda r: (r[0].status != "live", r[0].kickoff_at, r[0].id)
    )
    updated = max((f.synced_at for f, _ in ordered), default=None)
    return [teams[i] for i in team_ids if i in teams], [s for _, s in ordered], updated
