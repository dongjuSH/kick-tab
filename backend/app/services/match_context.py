"""What surrounds a match: both teams' latest official results, their places in the match's
table and their next matches (10 SEO, docs/seo-improve-plan.md §7.2).

Stored data only: this never asks the provider, whatever the caller, so the server render and
crawlers may read it for any match.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session, aliased

from app.core.kst import kst_date
from app.models.fixture import Fixture
from app.models.match_detail import TeamForm
from app.models.reference import Competition, Team
from app.models.standings import Standing
from app.schemas.match import MatchSummary
from app.schemas.match_detail import ContextResult, MatchContext, MatchTable, TeamContext
from app.schemas.standings import StandingRow
from app.seed.competitions import LEAGUE_IDS, UEFA_IDS, season_label
from app.services.fixtures import in_play, to_summary
from app.services.head_to_head import competition_names, result_for, team_names
from app.services.reference import DetailLookup, competition_ref, team_detail_lookup, team_ref
from app.services.standings import league_available, sync_state
from app.services.team_detail import RECENT, recent_results

TABLE_IDS = frozenset((*LEAGUE_IDS, *UEFA_IDS))


def merge_recent(
    stored: list[tuple[datetime, ContextResult]], form: list[tuple[datetime, ContextResult]]
) -> list[ContextResult]:
    """The latest RECENT results of both sources, newest first. The stored match list is always
    current but knows the supported competitions only; the team's official list (`team_forms`)
    knows every official match but may be days old. Each match counts once, as stored if it is."""
    by_id = {row[1].fixture_id: row for row in (*form, *stored)}
    rows = sorted(by_id.values(), key=lambda row: (row[0], row[1].fixture_id), reverse=True)
    return [item for _, item in rows[:RECENT]]


def _stored_results(session: Session, team_id: int) -> list[tuple[datetime, ContextResult]]:
    rows = []
    for r in recent_results(session, team_id):
        f, home = r.fixture, r.fixture.home_team_id == team_id
        opponent = r.away if home else r.home
        item = ContextResult(
            fixture_id=f.id,
            page_available=True,
            kickoff_date_kst=f.kickoff_date_kst,
            competition=r.competition.name_ko or r.competition.short_name,
            opponent_name=opponent.korean_name or opponent.name_en,
            venue="home" if home else "away",
            goals_for=f.goals_home if home else f.goals_away,
            goals_against=f.goals_away if home else f.goals_home,
            result=r.result,
        )
        rows.append((f.kickoff_at, item))
    return rows


def _form_results(
    session: Session, team_ids: tuple[int, int]
) -> dict[int, list[tuple[datetime, ContextResult]]]:
    """Each team's scored results of its stored official list (at most ten rows). The names and
    the pages of both lists are read together."""
    payloads: dict[int, list[dict[str, Any]]] = {
        form.team_id: [
            r for r in form.payload or []
            if r["goalsHome"] is not None and r["goalsAway"] is not None
        ]
        for form in session.scalars(select(TeamForm).where(TeamForm.team_id.in_(team_ids)))
    }
    ids = {r["fixtureId"] for payload in payloads.values() for r in payload}
    if not ids:
        return {}
    leagues, names = competition_names(session), team_names(session, list(payloads.values()))
    pages = set(
        session.scalars(
            select(Fixture.id)
            .join(Competition, Competition.id == Fixture.competition_id)
            .where(Competition.active, Fixture.id.in_(ids))
        )
    )
    return {
        team_id: _form_rows(team_id, payload, leagues, names, pages)
        for team_id, payload in payloads.items()
    }


def _form_rows(
    team_id: int,
    payload: list[dict[str, Any]],
    leagues: dict[int, str],
    names: dict[int, str],
    pages: set[int],
) -> list[tuple[datetime, ContextResult]]:
    rows = []
    for r in payload:
        home = r["homeId"] == team_id
        side = "away" if home else "home"
        kickoff = datetime.fromisoformat(r["kickoffAt"])
        item = ContextResult(
            fixture_id=r["fixtureId"],
            page_available=r["fixtureId"] in pages,
            kickoff_date_kst=kst_date(kickoff),
            competition=leagues.get(r.get("leagueId")) or r.get("leagueName") or "—",
            opponent_name=names.get(r[f"{side}Id"]) or r[f"{side}Name"] or "—",
            venue="home" if home else "away",
            goals_for=r["goalsHome"] if home else r["goalsAway"],
            goals_against=r["goalsAway"] if home else r["goalsHome"],
            result=result_for(r, team_id),
        )
        rows.append((kickoff, item))
    return rows


def _next_match(
    session: Session, fixture: Fixture, team_id: int, now: datetime, lookup: DetailLookup
) -> MatchSummary | None:
    """A scheduled match: the team's first match after it. Any other: its match in play, else
    the nearest one still to come. A kickoff that has passed is never "next", even while the
    provider has not switched it yet (Codex); without a confirmed time only its day counts."""
    upcoming = (Fixture.status == "scheduled") & or_(
        Fixture.kickoff_at >= now,
        and_(Fixture.status_short_raw == "TBD", Fixture.kickoff_date_kst >= kst_date(now)),
    )
    if fixture.status == "scheduled":
        wanted = upcoming & (Fixture.kickoff_at > fixture.kickoff_at)
    else:
        wanted = or_(in_play(now), upcoming)
    home, away = aliased(Team), aliased(Team)
    row = session.execute(
        select(Fixture, Competition, home, away)
        .join(Competition, Competition.id == Fixture.competition_id)
        .join(home, home.id == Fixture.home_team_id)
        .join(away, away.id == Fixture.away_team_id)
        .where(
            Competition.active,
            Fixture.id != fixture.id,
            or_(Fixture.home_team_id == team_id, Fixture.away_team_id == team_id),
            wanted,
        )
        .order_by(Fixture.status != "live", Fixture.kickoff_at, Fixture.id)
        .limit(1)
    ).first()
    return to_summary(*row, lookup) if row else None


def _table(session: Session, fixture: Fixture, lookup: DetailLookup) -> MatchTable | None:
    """Both teams' rows in the table of the match's own competition and season; None when that
    competition has no table, neither team is in it, or the standings page would not open for it
    (never collected, no data for the season): the card links there."""
    league, season = fixture.competition_id, fixture.season
    if (
        league not in TABLE_IDS
        or not league_available(session, league, season)
        or not sync_state(session, league, season, "standings").collected
    ):
        return None
    rows: dict[int, StandingRow] = {}
    for s, team in session.execute(
        select(Standing, Team)
        .join(Team, Team.id == Standing.team_id)
        .where(
            Standing.competition_id == league,
            Standing.season == season,
            Standing.team_id.in_([fixture.home_team_id, fixture.away_team_id]),
        )
        .order_by(Standing.group_order, Standing.rank)
    ):
        rows.setdefault(
            team.id,
            StandingRow(
                rank=s.rank,
                team=team_ref(team, lookup),
                played=s.played,
                win=s.win,
                draw=s.draw,
                lose=s.lose,
                goals_for=s.goals_for,
                goals_against=s.goals_against,
                goals_diff=s.goals_diff,
                points=s.points,
            ),
        )
    if not rows:
        return None
    return MatchTable(
        league=competition_ref(session.get(Competition, league)),
        season=season,
        season_label=season_label(season),
        rows=sorted(rows.values(), key=lambda row: row.rank),
    )


def read_context(session: Session, fixture: Fixture, now: datetime | None = None) -> MatchContext:
    now = now or datetime.now(UTC)
    lookup = team_detail_lookup(session)
    forms = _form_results(session, (fixture.home_team_id, fixture.away_team_id))

    def team(team_id: int) -> TeamContext:
        return TeamContext(
            recent=merge_recent(_stored_results(session, team_id), forms.get(team_id, [])),
            next=_next_match(session, fixture, team_id, now, lookup),
        )

    return MatchContext(
        home=team(fixture.home_team_id),
        away=team(fixture.away_team_id),
        table=_table(session, fixture, lookup),
    )
