"""Match context (10 SEO §7.2): recent results, table places and next matches from stored data.

Run: KICKTAB_DB_TESTS=1 uv run python -m pytest tests/test_match_context_db.py
Everything is written inside a rolled-back transaction of the dev database.
"""

import os
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.main import app
from app.models.fixture import Fixture
from app.models.match_detail import TeamForm
from app.models.reference import Team
from app.providers import api_football
from app.schemas.match_detail import ContextResult
from app.services.match_context import merge_recent, read_context

db_test = pytest.mark.skipif(
    os.environ.get("KICKTAB_DB_TESTS") != "1",
    reason="opt-in: set KICKTAB_DB_TESTS=1 (dev database, rolled back)",
)
NOW = datetime(2040, 1, 10, 12, 0, tzinfo=UTC)
HOME, AWAY, OTHER = 990_000_001, 990_000_002, 990_000_003


def result(fixture_id: int, day: int) -> tuple[datetime, ContextResult]:
    item = ContextResult(
        fixture_id=fixture_id, page_available=True, kickoff_date_kst=date(2026, 12, day),
        competition="컵", opponent_name="상대", venue="home", goals_for=1, goals_against=0,
        result="W",
    )
    return datetime(2026, 12, day, tzinfo=UTC), item


def test_an_old_official_list_never_hides_a_newer_stored_result():
    stored = [result(9, 28), result(7, 20), result(5, 10)]
    form = [result(7, 20), result(6, 15), result(5, 10), result(4, 5), result(3, 1)]
    assert [r.fixture_id for r in merge_recent(stored, form)] == [9, 7, 6, 5, 4]
    assert merge_recent([], []) == []
    # Listed twice in one source: still one row, and it pushes no other result out.
    assert [r.fixture_id for r in merge_recent([], [form[0], *form])] == [7, 6, 5, 4, 3]


@pytest.fixture
def session():
    from app.db.session import get_engine

    with get_engine().connect() as connection:
        transaction = connection.begin()
        try:
            yield Session(bind=connection, join_transaction_mode="create_savepoint")
        finally:
            transaction.rollback()


@pytest.fixture
def client(session, monkeypatch):
    def refuse(self, endpoint, params=None):
        raise AssertionError(f"provider asked for a match context: {endpoint}")

    monkeypatch.setattr(api_football.ApiFootballClient, "get", refuse)
    app.dependency_overrides[get_db] = lambda: session
    yield TestClient(app)
    app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def add(session):
    """Adds a match of made-up teams, copied from a stored row (so every column is real)."""
    template = session.scalar(select(Fixture).where(Fixture.competition_id == 39).limit(1))
    team = session.scalar(select(Team).limit(1))

    def copy(row, **changes):
        values = {c.key: getattr(row, c.key) for c in row.__mapper__.column_attrs}
        new = type(row)(**{**values, **changes})
        session.add(new)
        session.flush()
        return new

    for team_id in (HOME, AWAY, OTHER):
        copy(team, id=team_id, name_en=f"Team {team_id}", korean_name=None)

    def match(
        fixture_id, home, away, kickoff, status="scheduled", goals=(None, None), league=39, raw=None
    ):
        return copy(
            template, id=fixture_id, home_team_id=home, away_team_id=away, kickoff_at=kickoff,
            kickoff_date_kst=(kickoff + timedelta(hours=9)).date(), status=status,
            status_short_raw=raw or {"finished": "FT", "live": "1H"}.get(status, "NS"),
            finish_type="normal" if status == "finished" else None,
            goals_home=goals[0], goals_away=goals[1], competition_id=league, season=2026,
            synced_at=kickoff,
        )

    return match


@db_test
def test_next_match_follows_the_scheduled_match_and_now_for_any_other(session, add):
    day = timedelta(days=1)
    first = add(990_000_011, HOME, AWAY, NOW + 5 * day)
    sooner = add(990_000_012, HOME, OTHER, NOW + 2 * day)
    later = add(990_000_013, OTHER, HOME, NOW + 9 * day)
    context = read_context(session, first, NOW)
    assert context.home.next.id == later.id  # never the one before this match
    assert context.away.next is None

    over = add(990_000_014, HOME, AWAY, NOW - 3 * day, "finished", (2, 1))
    add(990_000_015, HOME, OTHER, NOW - 2 * day)  # kicked off long ago, never confirmed
    assert read_context(session, over, NOW).home.next.id == sooner.id
    live = add(990_000_016, HOME, OTHER, NOW - day / 24, "live", (0, 0))
    assert read_context(session, over, NOW).home.next.id == live.id
    assert read_context(session, live, NOW).home.next.id == sooner.id  # not itself


@db_test
def test_a_passed_kickoff_or_a_stale_live_row_never_hides_the_real_next_match(session, add):
    hour, day = timedelta(hours=1), timedelta(days=1)
    over = add(990_000_031, HOME, AWAY, NOW - 3 * day, "finished", (2, 1))
    late = add(990_000_032, HOME, OTHER, NOW - 2 * hour)  # due two hours ago, still scheduled
    page = add(990_000_033, HOME, AWAY, NOW - 3 * hour)  # the same on a scheduled match's page
    add(990_000_034, HOME, OTHER, NOW - 2 * day, "live", (0, 0))  # left live days ago
    coming = add(990_000_035, HOME, OTHER, NOW + day)
    for fixture in (over, late, page):
        assert read_context(session, fixture, NOW).home.next.id == coming.id
    # No time yet: a match of today counts although its placeholder time has passed.
    today = add(990_000_036, HOME, OTHER, NOW - hour, raw="TBD")
    assert read_context(session, over, NOW).home.next.id == today.id


@db_test
def test_recent_joins_stored_and_official_results_and_links_only_known_pages(session, add):
    day = timedelta(days=1)
    over = add(990_000_021, AWAY, HOME, NOW - day, "finished", (0, 3))
    session.add(TeamForm(team_id=HOME, fetched_at=NOW - 5 * day, payload=[
        {"fixtureId": 990_000_099, "kickoffAt": (NOW - 4 * day).isoformat(), "leagueId": 999_999,
         "leagueName": "Some Cup", "homeId": HOME, "homeName": "H", "awayId": 990_000_098,
         "awayName": "Far FC", "goalsHome": 0, "goalsAway": 1, "homeWinner": False,
         "awayWinner": True, "status": "FT"},
        {"fixtureId": 990_000_097, "kickoffAt": (NOW - 6 * day).isoformat(), "leagueId": 999_999,
         "leagueName": "Some Cup", "homeId": HOME, "homeName": "H", "awayId": 990_000_098,
         "awayName": "Far FC", "goalsHome": None, "goalsAway": None, "homeWinner": None,
         "awayWinner": None, "status": "WO"},
    ]))
    session.flush()
    recent = read_context(session, over, NOW).away.recent
    assert [(r.fixture_id, r.venue, r.goals_for, r.goals_against, r.result, r.page_available)
            for r in recent] == [
        (990_000_021, "away", 3, 0, "W", True),  # newer than the official list
        (990_000_099, "home", 0, 1, "L", False),  # no page of ours: no link; no score: left out
    ]
    assert recent[1].opponent_name == "Far FC" and recent[1].competition == "Some Cup"


@db_test
def test_every_state_answers_from_stored_data_with_its_own_table(client, session):
    ids = session.execute(
        select(Fixture.status, Fixture.id, Fixture.competition_id, Fixture.season)
        .where(Fixture.competition_id.in_((39, 2, 45)))
        .ext(distinct_on(Fixture.competition_id, Fixture.season, Fixture.status))
        .order_by(Fixture.competition_id, Fixture.season, Fixture.status, Fixture.id.desc())
    ).all()
    assert ids
    for status, fixture_id, league, season in ids:
        body = client.get(f"/api/v1/fixtures/{fixture_id}/context")
        assert body.status_code == 200, (status, fixture_id)
        table = body.json()["data"]["table"]
        if league == 45:
            assert table is None  # a domestic cup has no table
        elif table:
            assert (table["league"]["id"], table["season"]) == (league, season)
            ranks = [row["rank"] for row in table["rows"]]
            assert ranks == sorted(ranks) and len(ranks) <= 2
        if league == 39 and season == 2026:
            assert table and len(table["rows"]) == 2
    assert client.get("/api/v1/fixtures/999999999/context").status_code == 404
