"""Schedule and live sync for the current season (guide §6.5, OPS-001·003, LIVE-003·004).

- fixtures (every 60 min, 2026-12-06 - was 30): the collection period's calendar span
  (`collection_period`: recent match days and the next 28 from the stored schedule - not the
  display period, which runs to the season's end and is filled by `fixtures_season`), one
  /fixtures request per competition season that can play in it - a period may cross seasons,
  and one-off cups outside it cost nothing. A failed competition keeps its stored rows and is
  marked failed so the screen can tell "no matches" from "not collected" (CMP-004).
- fixtures_live (every 60 s, only while a match is live - kicked off within LIVE_MAX_AGE - or
  about to start): one /fixtures?live=<our leagues> request, plus /fixtures?ids= for tracked
  matches missing from the live answer (finished or delayed), 20 ids per request. Idle
  minutes make no request and leave no sync_runs row. The live answer's events and the full
  detail blocks of the id answers are stored as they come (chat 04), without extra requests.
- fixture_details (every 5 min, only when needed): `/fixtures?ids=` for recently finished
  matches whose final record is still missing (20 ids per request) - the "once at the
  finish" collection of match records (guide §6.5).
- prematch_lineups (on the clock every 5 min, only when a check is due - chat 04 8): the
  official lineup 40, 30, 20, 10 and 0 minutes before kickoff, `/fixtures?ids=` for the
  scheduled matches due (20 ids per request); an empty answer keeps a stored lineup.
- fixtures_season (chat 05, daily for the current season, manual for past ones): the whole
  season list, one /fixtures?league=&season= request per available competition (14).
"""

import logging
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.fixture import Fixture
from app.models.reference import Competition, CompetitionSeason
from app.providers.api_football import ApiFootballError
from app.services.fixtures import (
    FIXTURES_INTERVAL_MINUTES,
    collection_period,
    expire_unconfirmed_live,
    live_targets,
    needs_live_sync,
    overlaps,
    stored_seasons,
    upsert_fixtures,
)
from app.services.match_detail import (
    FINAL_STATUSES,
    final_record_targets,
    goal_recheck_targets,
    mark_record_failures,
    needs_final_records,
    needs_prematch_lineups,
    prematch_lineup_targets,
    store_fixture_records,
    store_prematch_lineups,
    without_lost_blocks,
)
from app.services.reference import managed_seasons
from app.sync.reference import FATAL
from app.sync.registry import JobContext, JobPartialFailure, register_job

logger = logging.getLogger(__name__)
IDS_PER_REQUEST = 20


def _available_competitions(session: Session, season: int) -> list[CompetitionSeason]:
    return list(
        session.scalars(
            select(CompetitionSeason)
            .join(Competition, Competition.id == CompetitionSeason.competition_id)
            .where(
                CompetitionSeason.season == season,
                CompetitionSeason.availability == "available",
                Competition.active,
            )
            .order_by(Competition.sort_order)
        )
    )


@register_job(
    "fixtures",
    description="Schedule of the collection period (1 request per competition season)",
    # Hourly (user decision 2026-12-06): near changes - kickoff times, postponements, newly
    # drawn cup and UEFA ties - show within an hour; SYNC_DELAY and the TOP 5 freshness check
    # allow about two missed runs.
    schedule={"trigger": "interval", "minutes": FIXTURES_INTERVAL_MINUTES},
)
def sync_fixtures(ctx: JobContext) -> None:
    session = ctx.session
    start, end = collection_period(session).bounds()
    stored = stored_seasons(session, start, end)
    competitions = [
        row
        for season in managed_seasons()
        for row in _available_competitions(session, season)
        if overlaps(row, start, end, stored)
    ]
    if not competitions:
        raise JobPartialFailure("No available competitions: run the reference job first")

    # The provider filters by UTC date; a KST day starts at 15:00 UTC the day before.
    params = {
        "from": (start - timedelta(days=1)).isoformat(),
        "to": end.isoformat(),
        "timezone": "UTC",
    }
    client = ctx.api_football()
    failed: list[int] = []
    for index, row in enumerate(competitions):
        now = datetime.now(UTC)
        try:
            result = client.get(
                "/fixtures", {**params, "league": row.competition_id, "season": row.season}
            )
        except ApiFootballError as exc:
            logger.warning("fixtures %s failed: %s", row.competition_id, type(exc).__name__)
            pending = competitions[index:] if isinstance(exc, FATAL) else [row]
            for item in pending:
                item.fixtures_failed_at = now
                failed.append(item.competition_id)
            session.commit()
            if isinstance(exc, FATAL):
                break
            continue
        items = result.response or []
        saved = upsert_fixtures(session, items, now)
        if saved < len(items):
            # Some fixtures could not be stored (chat 05): a failed run for this competition.
            # The saved rows stay; the last success and its window are left as they were.
            row.fixtures_failed_at = now
            failed.append(row.competition_id)
        else:
            row.fixtures_synced_at = now
            row.fixtures_window_start = start
            row.fixtures_window_end = end
        session.commit()
        logger.info("fixtures %s: %d of %d saved", row.competition_id, saved, len(items))
    if failed:
        raise JobPartialFailure(f"Failed competitions: {', '.join(map(str, failed))}")


@register_job(
    "fixtures_season",
    description="Whole-season fixture list of one season (1 request per competition)",
    # 13:00 KST daily for the current season: no European match is live then, and finished
    # matches missed while the 21-day sync was down are filled in. Past seasons: manual
    # (`python -m app.sync fixtures_season season=2025`).
    schedule={"trigger": "cron", "hour": 4, "minute": 0},
)
def sync_season_fixtures(ctx: JobContext) -> None:
    """HIST-001·003: every fixture of each available competition in one season.

    Rows are upserted by fixture id, so a re-run never duplicates and a new season never
    removes an older one. A failed competition keeps its stored rows and records
    `season_fixtures_failed_at` (CMP-004). Match records are not bulk-loaded: the detail
    page fetches them once when first opened (chat 04)."""
    session = ctx.session
    season = int(ctx.params.get("season", settings.current_season))
    if season not in managed_seasons():
        raise JobPartialFailure(f"Season {season} is not managed")
    competitions = _available_competitions(session, season)
    # `league=528,556` (manual): only those competitions (new ones, without reloading all).
    only = {int(x) for x in str(ctx.params.get("league", "")).split(",") if x.strip()}
    if only:
        competitions = [row for row in competitions if row.competition_id in only]
    if not competitions:
        raise JobPartialFailure(f"No available competitions in {season}: run reference first")

    client = ctx.api_football()
    failed: list[int] = []
    for index, row in enumerate(competitions):
        now = datetime.now(UTC)
        try:
            result = client.get(
                "/fixtures",
                {"league": row.competition_id, "season": season, "timezone": "UTC"},
            )
        except ApiFootballError as exc:
            logger.warning("season fixtures %s failed: %s", row.competition_id, type(exc).__name__)
            pending = competitions[index:] if isinstance(exc, FATAL) else [row]
            for item in pending:
                item.season_fixtures_failed_at = now
                failed.append(item.competition_id)
            session.commit()
            if isinstance(exc, FATAL):
                break
            continue
        items = result.response or []
        try:
            saved = upsert_fixtures(session, items, now)
        except SQLAlchemyError as exc:
            # This competition's batch is undone; stored rows stay and the next one goes on.
            session.rollback()
            logger.warning(
                "season fixtures %s not saved: %s", row.competition_id, type(exc).__name__
            )
            row.season_fixtures_failed_at = now
            failed.append(row.competition_id)
            session.commit()
            continue
        if saved < len(items):
            # Part of the answer could not be stored: keep what was saved, but this run is a
            # failure - the last complete load (if any) keeps its time.
            row.season_fixtures_failed_at = now
            failed.append(row.competition_id)
        else:
            row.season_fixtures_synced_at = now
        session.commit()
        logger.info(
            "season fixtures %s/%s: %d of %d saved", row.competition_id, season, saved, len(items)
        )
    if failed:
        raise JobPartialFailure(f"Failed competitions: {', '.join(map(str, failed))}")


def _live_precheck(session: Session, params: Mapping[str, Any]) -> bool:
    # Runs every minute even with nothing to follow, so a live row that dropped out of
    # following is corrected within a minute (no external request).
    now = datetime.now(UTC)
    expired = expire_unconfirmed_live(session, now)
    if expired:
        session.commit()
        logger.warning("live rows no longer followed stored as unknown: %d", expired)
    return bool(params.get("force")) or needs_live_sync(session, now)


@register_job(
    "fixtures_live",
    description="Live scores while a supported match is live or past its kickoff",
    schedule={"trigger": "interval", "seconds": 60},
    precheck=_live_precheck,
)
def sync_live(ctx: JobContext) -> None:
    session = ctx.session
    # Competition ids only (any managed season): a tournament held in an earlier season's
    # calendar - e.g. a club world cup or super cup - is followed as well.
    league_ids = sorted({
        row.competition_id
        for season in managed_seasons()
        for row in _available_competitions(session, season)
    })
    now = datetime.now(UTC)
    tracked = set(live_targets(session, now))

    client = ctx.api_football()
    result = client.get(
        "/fixtures", {"live": "-".join(map(str, league_ids)), "timezone": "UTC"}
    )
    # The live list is what is in play now: a resumed match counts as live whatever its kickoff.
    seen = store_fixture_records(session, result.response or [], now, listed_live=True)
    session.commit()

    # Recheck tracked fixtures the live response did not update (LIVE-003).
    missing = sorted(tracked - seen)
    failed: list[int] = []
    for i in range(0, len(missing), IDS_PER_REQUEST):
        chunk = missing[i : i + IDS_PER_REQUEST]
        result = client.get("/fixtures", {"ids": "-".join(map(str, chunk)), "timezone": "UTC"})
        seen = store_fixture_records(session, result.response or [], datetime.now(UTC))
        failed.extend(sorted(set(chunk) - seen))
        session.commit()
    if failed:
        raise JobPartialFailure(f"Failed live fixtures: {', '.join(map(str, failed))}")


def _prematch_precheck(session: Session, params: Mapping[str, Any]) -> bool:
    return needs_prematch_lineups(session, datetime.now(UTC))


@register_job(
    "prematch_lineups",
    description="Official lineups 40/30/20/10/0 min before kickoff (1 request per 20 matches)",
    # On the clock (every kickoff is on a five-minute mark): one run per check, see
    # PREMATCH_CHECKS. No start-up catch-up (scheduler.NO_CATCH_UP).
    schedule={"trigger": "cron", "minute": "*/5"},
    precheck=_prematch_precheck,
)
def sync_prematch_lineups(ctx: JobContext) -> None:
    session = ctx.session
    targets = prematch_lineup_targets(session, datetime.now(UTC))
    client = ctx.api_football()
    failed: list[int] = []
    stored = 0
    for i in range(0, len(targets), IDS_PER_REQUEST):
        chunk = targets[i : i + IDS_PER_REQUEST]
        now = datetime.now(UTC)
        try:
            result = client.get("/fixtures", {"ids": "-".join(map(str, chunk)), "timezone": "UTC"})
        except ApiFootballError as exc:
            logger.warning("prematch_lineups failed: %s", type(exc).__name__)
            mark_record_failures(session, chunk, now, prematch=True)  # stored lineups stay
            session.commit()
            failed += chunk
            if isinstance(exc, FATAL):
                break
            continue
        seen, saved = store_prematch_lineups(session, result.response or [], now)
        stored += len(saved)
        missing = sorted(set(chunk) - seen)
        mark_record_failures(session, missing, now, prematch=True)
        failed.extend(missing)
        session.commit()
    logger.info("prematch_lineups: %d matches checked, %d lineups stored", len(targets), stored)
    if failed:
        raise JobPartialFailure(f"Failed fixtures: {', '.join(map(str, failed))}")


def _final_records_precheck(session: Session, params: Mapping[str, Any]) -> bool:
    return bool(params.get("fixtures")) or needs_final_records(session, datetime.now(UTC))


def _named_final_fixtures(session: Session, value: str) -> list[int]:
    """`fixtures=1,2,3`: finished matches to read again by hand (at most 100), e.g. when the
    provider corrected a timeline after the final read (⑥ 2026-12-13)."""
    ids = sorted({int(v) for v in value.split(",") if v.strip()})
    if not ids or ids[0] <= 0 or len(ids) > 100:
        raise ValueError("fixtures=<id,id,...> takes 1 to 100 match ids")
    return list(session.scalars(
        select(Fixture.id).where(Fixture.id.in_(ids), Fixture.status.in_(FINAL_STATUSES))
        .order_by(Fixture.id)
    ))


@register_job(
    "fixture_details",
    description="Final records of recently finished matches (1 request per 20 matches)",
    schedule={"trigger": "interval", "minutes": 5},
    precheck=_final_records_precheck,
)
def sync_final_records(ctx: JobContext) -> None:
    """Every five minutes: matches finished within the window whose final records are not
    stored yet, and those whose goals still differ from the score. By hand, `fixtures=1,2,3`
    reads those finished matches again through the same path (the timeline keeps known ids,
    see `save_events`)."""
    session = ctx.session
    named = ctx.params.get("fixtures")
    rechecked: set[int] = set()
    if named:
        targets = _named_final_fixtures(session, str(named))
    else:
        started = datetime.now(UTC)
        targets = final_record_targets(session, started)
        rechecked = set(goal_recheck_targets(session, started))
        targets += sorted(rechecked)
    client = ctx.api_football()
    failed: list[int] = []
    for i in range(0, len(targets), IDS_PER_REQUEST):
        chunk = targets[i : i + IDS_PER_REQUEST]
        now = datetime.now(UTC)
        try:
            result = client.get("/fixtures", {"ids": "-".join(map(str, chunk)), "timezone": "UTC"})
        except ApiFootballError as exc:
            logger.warning("fixture_details failed: %s", type(exc).__name__)
            mark_record_failures(session, chunk, now)
            session.commit()
            failed += chunk
            if isinstance(exc, FATAL):
                break
            continue
        items = without_lost_blocks(session, result.response or [], rechecked)
        seen = store_fixture_records(session, items, now)
        missing = sorted(set(chunk) - seen)
        mark_record_failures(session, missing, now)
        failed.extend(missing)
        session.commit()
    if failed:
        raise JobPartialFailure(f"Failed fixtures: {', '.join(map(str, failed))}")
