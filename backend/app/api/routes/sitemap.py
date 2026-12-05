"""What the sitemap lists (10 SEO C): the public pages that answer 200 with real stored data.

Read in a few bulk queries from stored data only (nothing reaches the provider), with the
same rules the pages' own APIs use, so a listed address never answers 404 or shows only a
title:
- a team: the team-detail allow set (`/teams/{id}`, D-15) — current-season members of a
  league whose team list was collected;
- a table: a supported season, a competition offered that season (`_league`), the table
  collected and stored (`GET /standings`);
- a player ranking: its list collected and at least one entry the page shows (0 is never
  shown, `GET /player-rankings`);
- a UEFA knockout stage: at least one stored match of that stage (placeholders only — "대진
  미정" — are left out; `GET /standings/knockouts`);
- a match (SEO D): a stored match of a supported season in an active competition with both
  teams stored (`GET /fixtures/{id}`), except cancelled matches (their page stays and is not
  noindex — only the sitemap leaves them out) and matches of an unknown status;
- past results (SEO D): the first page of a supported season, and of that season with one
  competition it offers, when `GET /results` answers 200 with matches — a competition in scope
  was collected (else 503) and at least one finished match is stored. Later pages are not
  listed: they are found through the page links (guide §10.6 Q6).
Membership not yet known for some league is reported in `meta.partial` (the listed teams are
still certain); a store that cannot be read is 503, never an empty list.
"""

from collections import defaultdict
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, aliased

from app.api.errors import ApiError
from app.db.session import get_db
from app.models.fixture import Fixture
from app.models.reference import Competition, CompetitionSeason, Team
from app.models.standings import LeagueSync, Player, PlayerRanking, PlayerSeasonStat, Standing
from app.schemas.common import ApiModel
from app.schemas.schedule import SeasonItem
from app.seed.competitions import COMPETITION_IDS, UEFA_IDS
from app.services.knockouts import ROUNDS, STAGES
from app.services.results import SeasonCoverage, season_coverage, supported_seasons
from app.services.standings import (
    GOALKEEPER,
    STANDINGS_IDS,
    SavesLine,
    aggregate_saves,
)
from app.services.team_detail import current_members, unsynced_leagues

router = APIRouter(tags=["sitemap"])
Db = Annotated[Session, Depends(get_db)]
UNKNOWN = "사이트맵 목록을 지금 만들 수 없습니다. 잠시 후 다시 시도해 주세요."
# Ranking types in the page's order; "goals" is the page's default (no `type` in its address).
RANKING_TYPES = ("goals", "assists", "yellow", "red", "saves")
# Match statuses whose page is listed (guide §10.6 D, Q1·Q2): cancelled matches keep their page
# but are left out here; an unknown status is not stated as anything.
LISTED_STATUSES = ("scheduled", "live", "finished", "postponed", "abandoned")


class SitemapTable(ApiModel):
    league: int
    season: int
    # Ranking types with a shown list, in RANKING_TYPES order.
    types: list[str]
    # UEFA knockout stages with at least one stored match, in stage order.
    stages: list[str]


class SitemapResults(ApiModel):
    season: int
    # One competition of the season; null = the whole season.
    competition: int | None


class SitemapData(ApiModel):
    seasons: list[SeasonItem]
    teams: list[int]
    tables: list[SitemapTable]
    # Match ids, ascending.
    matches: list[int]
    # First pages of past results, newest season first, the whole season before its
    # competitions (in the competitions' order).
    results: list[SitemapResults]


class SitemapResponse(ApiModel):
    data: SitemapData
    # `partial`: what could not be told yet ("teams": some league's team list never collected).
    meta: dict[str, list[str]]


def _offered(db: Session, seasons: list[int]) -> set[tuple[int, int]]:
    """(league, season) the standings page opens (`_league`): the competition exists and the
    provider has data for that season."""
    return set(
        db.execute(
            select(CompetitionSeason.competition_id, CompetitionSeason.season)
            .join(Competition, Competition.id == CompetitionSeason.competition_id)
            .where(
                CompetitionSeason.competition_id.in_(STANDINGS_IDS),
                CompetitionSeason.season.in_(seasons),
                CompetitionSeason.availability == "available",
            )
        ).all()
    )


def _collected(db: Session, seasons: list[int]) -> set[tuple[int, int, str]]:
    return set(
        db.execute(
            select(LeagueSync.competition_id, LeagueSync.season, LeagueSync.kind).where(
                LeagueSync.competition_id.in_(STANDINGS_IDS),
                LeagueSync.season.in_(seasons),
                LeagueSync.synced_at.is_not(None),
            )
        ).all()
    )


def _with_table(db: Session, seasons: list[int]) -> set[tuple[int, int]]:
    return set(
        db.execute(
            select(Standing.competition_id, Standing.season)
            .join(Team, Team.id == Standing.team_id)
            .where(Standing.competition_id.in_(STANDINGS_IDS), Standing.season.in_(seasons))
            .group_by(Standing.competition_id, Standing.season)
        ).all()
    )


def _with_top_list(db: Session, seasons: list[int]) -> set[tuple[int, int, str]]:
    """Provider top lists with an entry the page shows: a stored player, a value that is
    not 0 (a missing value is shown as "—")."""
    return set(
        db.execute(
            select(PlayerRanking.competition_id, PlayerRanking.season, PlayerRanking.type)
            .join(Player, Player.id == PlayerRanking.player_id)
            .where(
                PlayerRanking.competition_id.in_(STANDINGS_IDS),
                PlayerRanking.season.in_(seasons),
                or_(PlayerRanking.value.is_(None), PlayerRanking.value != 0),
            )
            .group_by(PlayerRanking.competition_id, PlayerRanking.season, PlayerRanking.type)
        ).all()
    )


def _with_saves(db: Session, seasons: list[int]) -> set[tuple[int, int]]:
    """Saves are summed from goalkeeper lines as the page does (`aggregate_saves`): a list
    whose every total is 0 shows nothing."""
    lines: dict[tuple[int, int], list[SavesLine]] = defaultdict(list)
    for league, season, *line in db.execute(
        select(
            PlayerSeasonStat.competition_id,
            PlayerSeasonStat.season,
            PlayerSeasonStat.player_id,
            PlayerSeasonStat.team_id,
            PlayerSeasonStat.saves,
            PlayerSeasonStat.appearances,
        )
        .where(
            PlayerSeasonStat.competition_id.in_(STANDINGS_IDS),
            PlayerSeasonStat.season.in_(seasons),
            PlayerSeasonStat.position == GOALKEEPER,
        )
        .order_by(PlayerSeasonStat.player_id, PlayerSeasonStat.team_id)
    ):
        lines[(league, season)].append(SavesLine(*line))
    shown = set()
    for key, group in lines.items():
        ranked, _ = aggregate_saves(group)
        if any(r.saves != 0 for r in ranked):
            shown.add(key)
    return shown


def _with_knockouts(db: Session, seasons: list[int]) -> set[tuple[int, int, str]]:
    home, away = aliased(Team), aliased(Team)
    stage_of = {round_name: stage for stage, round_name in ROUNDS.items()}
    rows = db.execute(
        select(Fixture.competition_id, Fixture.season, Fixture.round)
        .join(home, home.id == Fixture.home_team_id)
        .join(away, away.id == Fixture.away_team_id)
        .where(
            Fixture.competition_id.in_(UEFA_IDS),
            Fixture.season.in_(seasons),
            Fixture.round.in_(list(ROUNDS.values())),
            Fixture.status != "cancelled",
        )
        .group_by(Fixture.competition_id, Fixture.season, Fixture.round)
    ).all()
    return {(league, season, stage_of[round_name]) for league, season, round_name in rows}


def _matches(db: Session, seasons: list[int]) -> list[int]:
    home, away = aliased(Team), aliased(Team)
    return list(
        db.scalars(
            select(Fixture.id)
            .join(Competition, Competition.id == Fixture.competition_id)
            .join(home, home.id == Fixture.home_team_id)
            .join(away, away.id == Fixture.away_team_id)
            .where(
                Competition.active,
                Fixture.season.in_(seasons),
                Fixture.status.in_(LISTED_STATUSES),
            )
            .order_by(Fixture.id)
        )
    )


def _finished(db: Session, seasons: list[int]) -> dict[tuple[int, int], int]:
    """Finished matches the past results list shows, per (season, competition)."""
    home, away = aliased(Team), aliased(Team)
    rows = db.execute(
        select(Fixture.season, Fixture.competition_id, func.count())
        .join(Competition, Competition.id == Fixture.competition_id)
        .join(home, home.id == Fixture.home_team_id)
        .join(away, away.id == Fixture.away_team_id)
        .where(Competition.active, Fixture.season.in_(seasons), Fixture.status == "finished")
        .group_by(Fixture.season, Fixture.competition_id)
    ).all()
    return {(season, league): count for season, league, count in rows}


def _results(
    seasons: list[int], coverage: dict[int, SeasonCoverage], finished: dict[tuple[int, int], int]
) -> list[SitemapResults]:
    listed = []
    for season in seasons:
        loaded = [
            league
            for league in coverage[season].available_ids
            if league not in coverage[season].never_loaded_ids and league in COMPETITION_IDS
        ]
        if not loaded:
            continue  # `GET /results` answers 503 (never collected)
        if any(count for (year, _), count in finished.items() if year == season):
            listed.append(SitemapResults(season=season, competition=None))
        listed.extend(
            SitemapResults(season=season, competition=league)
            for league in loaded
            if finished.get((season, league), 0) > 0
        )
    return listed


def build_sitemap(db: Session) -> SitemapResponse:
    seasons = supported_seasons(db)
    ids = [item.season for item in seasons]
    offered = _offered(db, ids)
    collected = _collected(db, ids)
    tables_stored = _with_table(db, ids)
    top_lists = _with_top_list(db, ids)
    saves = _with_saves(db, ids)
    knockouts = _with_knockouts(db, ids)
    coverage = {season: season_coverage(db, season) for season in ids}
    never_loaded = {season: set(coverage[season].never_loaded_ids) for season in ids}

    tables = []
    for season in ids:
        for league in STANDINGS_IDS:
            key = (league, season)
            shown = key in offered and key in tables_stored and (*key, "standings") in collected
            if not shown:
                continue
            types = [
                kind
                for kind in RANKING_TYPES
                if (*key, "player_stats" if kind == "saves" else kind) in collected
                and (key in saves if kind == "saves" else (*key, kind) in top_lists)
            ]
            stages = (
                [stage for stage in STAGES if (*key, stage) in knockouts]
                if league in UEFA_IDS and league not in never_loaded[season]
                else []
            )
            tables.append(SitemapTable(league=league, season=season, types=types, stages=stages))

    members = current_members(db)
    known = set(db.scalars(select(Team.id).where(Team.id.in_(members)))) if members else set()
    partial = ["teams"] if unsynced_leagues(db) else []
    return SitemapResponse(
        data=SitemapData(
            seasons=seasons,
            teams=sorted(known),
            tables=tables,
            matches=_matches(db, ids),
            results=_results(ids, coverage, _finished(db, ids)),
        ),
        meta={"partial": partial},
    )


@router.get("/sitemap")
def read_sitemap(db: Db) -> SitemapResponse:
    try:
        return build_sitemap(db)
    except SQLAlchemyError:
        raise ApiError(503, "UPSTREAM_UNAVAILABLE", UNKNOWN) from None
