"""A lineup player's season records for the window of the match detail (04, 2026-12-17).

Database only, for the match's season and the team the player was with in that match; another
club's records are never added. Each competition comes whole from the first source that has
it: the team page's lines, the lineup teams' lines, then the league-wide player lines.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models.fixture import Fixture
from app.models.lineup_records import LineupTeamStat, LineupTeamSync
from app.models.match_detail import FixtureDetail
from app.models.reference import Competition
from app.models.standings import PlayerSeasonStat
from app.models.team_detail import TeamPlayerStat, TeamSync
from app.services.team_detail import played_competitions

# available: lines to show. no_team_records / no_player_records: the team season was collected
# and holds nothing for the team / for this player. not_collected: nobody has asked yet.
SeasonStatus = Literal["available", "no_team_records", "no_player_records", "not_collected"]


@dataclass(frozen=True)
class SeasonLine:
    league_id: int
    competition: Competition | None  # None: a league outside our master
    name: str
    appearances: int | None
    goals: int | None
    assists: int | None
    rating: Decimal | None
    synced_at: datetime


@dataclass(frozen=True)
class PlayerSeason:
    status: SeasonStatus
    lines: list[SeasonLine]
    # The team has finished a match of a competition of ours that no source has a line of: the
    # lines shown are not the whole season, and a player without any may still have one there.
    partial: bool = False

    @property
    def updated_at(self) -> datetime | None:
        """The oldest success among the lines shown."""
        return min((line.synced_at for line in self.lines), default=None)


def lineup_team_of(session: Session, fixture: Fixture, player_id: int) -> int | None:
    """The team whose stored lineup of this match holds the player, else None."""
    detail = session.get(FixtureDetail, fixture.id)
    for block in (detail.lineups if detail else None) or []:
        team_id = (block.get("team") or {}).get("id")
        if team_id not in (fixture.home_team_id, fixture.away_team_id):
            continue
        for entry in (*(block.get("startXI") or []), *(block.get("substitutes") or [])):
            if ((entry or {}).get("player") or {}).get("id") == player_id:
                return team_id
    return None


def _collected(session: Session, team_id: int, season: int) -> bool:
    """Some collection of the whole team season has succeeded."""
    team = session.get(TeamSync, (team_id, season, "player_stats"))
    lineup = session.get(LineupTeamSync, (team_id, season))
    return any(row is not None and row.synced_at is not None for row in (team, lineup))


def read_player_season(session: Session, team_id: int, season: int, player_id: int) -> PlayerSeason:
    master = {c.id: c for c in session.scalars(select(Competition))}
    # This season the provider also lists last season's line of a competition not played yet
    # (see `played_competitions`); a finished season needs no such check.
    current = season == settings.current_season
    played = played_competitions(session, team_id, season)

    def shown(league_id: int) -> bool:
        return not current or league_id not in master or league_id in played

    lines: dict[int, SeasonLine] = {}
    covered: set[int] = set()
    for model, league in (
        (TeamPlayerStat, TeamPlayerStat.competition_id),
        (LineupTeamStat, LineupTeamStat.league_id),
        (PlayerSeasonStat, PlayerSeasonStat.competition_id),
    ):
        here = (model.team_id == team_id, model.season == season)
        covered |= set(session.scalars(select(league).where(*here).distinct()))
        for row, league_id in session.execute(
            select(model, league).where(*here, model.player_id == player_id)
        ):
            if league_id in lines or not shown(league_id):
                continue
            competition = master.get(league_id)
            lines[league_id] = SeasonLine(
                league_id=league_id,
                competition=competition,
                name=competition.short_name if competition else row.league_name,
                appearances=row.appearances,
                goals=row.goals,
                assists=row.assists,
                rating=row.rating,
                synced_at=row.synced_at,
            )

    partial = bool(played - covered)
    if lines:
        ordered = sorted(
            lines.values(),
            key=lambda line: (
                line.competition is None,
                line.competition.sort_order if line.competition else 0,
                line.name,
                line.league_id,
            ),
        )
        return PlayerSeason("available", ordered, partial=partial)
    if not _collected(session, team_id, season):
        return PlayerSeason("not_collected", [])
    if any(shown(league_id) for league_id in covered):
        return PlayerSeason("no_player_records", [], partial=partial)
    return PlayerSeason("no_team_records", [], partial=partial)
