"""Lineup teams' season records, their collection and the player season API (04 lineup stage
2). Own data only; opt-in and always rolled back.

Run: KICKTAB_DB_TESTS=1 uv run python -m pytest tests/test_lineup_records_db.py
"""

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, delete, event, func, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.config import settings
from app.db.session import get_db, get_engine
from app.main import app
from app.models.fixture import Fixture
from app.models.lineup_records import (
    CoachNameKo,
    LineupRecordDay,
    LineupTeamStat,
    LineupTeamSync,
)
from app.models.match_detail import FixtureDetail
from app.models.reference import Competition, CompetitionSeason, Team, TeamCompetitionSeason
from app.models.standings import Player, PlayerSeasonStat
from app.models.team_detail import TeamPlayerStat, TeamSync
from app.providers.api_football import ApiFootballClient
from app.providers.api_quota import MemoryQuota
from app.seed.competitions import COMPETITIONS, LEAGUE_IDS
from app.services import lineup_records as records
from app.services.coach_names import (
    ConfirmedCoach,
    coach_names_ko,
    save_confirmed,
    save_operator_by_name,
)
from app.services.name_ko import shown_players
from app.services.standings import IncompleteData
from app.sync import lineup_records as job
from app.sync.registry import JobContext, JobPartialFailure
from tests.test_name_ko_db import _coach_schema as coach_schema

pytestmark = pytest.mark.skipif(
    os.environ.get("KICKTAB_DB_TESTS") != "1",
    reason="opt-in: set KICKTAB_DB_TESTS=1 to run against the dev database (rolled back)",
)

SEASON = settings.current_season
BIG, SMALL, OTHER = 990_001, 990_002, 990_003  # a five-league club and two outside ones
MATCH, CUP, OUTSIDE = 990_100, 2, 990_777
KICKOFF = datetime(2026, 12, 1, 20, tzinfo=UTC)


@pytest.fixture
def session():
    with get_engine().connect() as connection:
        transaction = connection.begin()
        try:
            made = Session(bind=connection, join_transaction_mode="create_savepoint")
            _seed(made)
            yield made
        finally:
            if transaction.is_active:
                transaction.rollback()


@pytest.fixture
def client(session):
    app.dependency_overrides[get_db] = lambda: session
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def lineup(team, *players, coach=None, colors=None):
    return {
        "team": {"id": team, "colors": {"player": {"primary": colors}} if colors else None},
        "formation": "4-3-3",
        "coach": coach or {},
        "startXI": [{"player": {"id": i, "name": f"P{i}", "pos": "M"}} for i in players],
        "substitutes": [],
    }


def add_match(session, fixture_id, home, away, *, blocks, kickoff=KICKOFF, status="finished"):
    finished = status == "finished"
    session.add(
        Fixture(
            id=fixture_id,
            competition_id=CUP,
            season=SEASON,
            kickoff_at=kickoff,
            kickoff_date_kst=kickoff.date(),
            status=status,
            finish_type="normal" if finished else None,
            status_short_raw="FT" if finished else "NS",
            home_team_id=home,
            away_team_id=away,
            goals_home=1 if finished else None,
            goals_away=0 if finished else None,
            synced_at=kickoff,
        )
    )
    session.flush()
    session.add(
        FixtureDetail(
            fixture_id=fixture_id,
            lineups=blocks,
            players=[],
            fetched_at=kickoff,
            fetched_status=status,
        )
    )
    session.flush()


def _seed(session):
    # Rolled back: this week's TOP 5 rows point at real fixtures of the season.
    session.execute(text("DELETE FROM weekly_top_matches"))
    session.execute(delete(Fixture).where(Fixture.season == SEASON))
    coach_schema(session)  # 0035 until it is applied to the shared DB (rolled back)
    session.execute(delete(CoachNameKo))  # rolled back; the shared DB holds real names
    session.execute(text("DELETE FROM coach_names_by_name"))
    for order, seed in enumerate(COMPETITIONS):
        if seed.id in (*LEAGUE_IDS, CUP) and session.get(Competition, seed.id) is None:
            session.add(
                Competition(
                    id=seed.id,
                    group_key=seed.group_key,
                    type=seed.type,
                    name_en=seed.short_name,
                    short_name=seed.short_name,
                    sort_order=order,
                )
            )
    session.flush()
    for league in (*LEAGUE_IDS, CUP):
        row = session.get(CompetitionSeason, (league, SEASON))
        if row is None:
            row = CompetitionSeason(competition_id=league, season=SEASON, label="2026-27")
            session.add(row)
        row.availability, row.teams_synced_at = "available", KICKOFF
        session.flush()
    session.add_all(Team(id=i, name_en=f"Team {i}") for i in (BIG, SMALL, OTHER))
    session.flush()
    session.add(TeamCompetitionSeason(team_id=BIG, competition_id=LEAGUE_IDS[0], season=SEASON))
    add_match(session, MATCH, BIG, SMALL, blocks=[lineup(BIG, 501), lineup(SMALL, 601, 602)])


# ---- collection --------------------------------------------------------------------------


def entry(player, *lines):
    return {
        "player": {"id": player, "name": f"P{player}"},
        "statistics": [
            {
                "team": {"id": team},
                "league": {"id": league, "name": name, "season": SEASON},
                "games": {"appearences": apps, "rating": "7.25"},
                "goals": {"total": goals, "assists": None},
            }
            for team, league, name, apps, goals in lines
        ],
    }


ANSWER = [
    entry(
        601,
        (SMALL, CUP, "Champions League", 5, 2),
        (SMALL, OUTSIDE, "Eredivisie", 12, 4),
        (SMALL, 667, "Friendlies Clubs", 3, 1),
        (OTHER, OUTSIDE, "Eredivisie", 2, 0),
    ),
    entry(603, (SMALL, OUTSIDE, "Eredivisie", 1, None)),
]


def run(session, monkeypatch, pages, params=None, *, quota=None, status=200, guard=None):
    """Run the job against a provider that answers `pages` (one list of entries a page)."""
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(dict(request.url.params))
        page = int(request.url.params["page"])
        answer = pages[page - 1] if page <= len(pages) else []
        return httpx.Response(
            status,
            json={
                "errors": [],
                "paging": {"current": page, "total": len(pages)},
                "response": answer,
            },
        )

    def fake(self, **_):
        api = ApiFootballClient(
            SecretStr("test"),
            transport=httpx.MockTransport(handler),
            quota=quota or MemoryQuota(1000),
            sleep=lambda _: None,
        )
        api.before_request = guard or api.before_request
        self._clients.append(api)
        return api

    monkeypatch.setattr(JobContext, "api_football", fake)
    if isinstance(quota, records.DailyCapQuota):
        monkeypatch.setattr(job, "DailyCapQuota", lambda *_: quota)
    ctx = JobContext(session=session, params=params or {"all": "1"}, job="lineup_team_records")
    failure = None
    try:
        job.sync_lineup_team_records(ctx)
    except JobPartialFailure as exc:
        failure = str(exc)
    return calls, failure, ctx


def stored(session, team=SMALL):
    return {
        (row.player_id, row.league_id): (row.league_name, row.appearances, row.goals, row.rating)
        for row in session.scalars(select(LineupTeamStat).where(LineupTeamStat.team_id == team))
    }


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_outside_teams_are_stored_without_players_or_competitions(session, monkeypatch):
    before = [count(session, m) for m in (Player, Competition)], shown_players(session)
    calls, failure, _ = run(session, monkeypatch, [ANSWER])
    assert failure is None and [c["team"] for c in calls] == [str(SMALL)]  # BIG is covered
    assert stored(session) == {
        (601, CUP): ("Champions League", 5, 2, Decimal("7.250")),
        (601, OUTSIDE): ("Eredivisie", 12, 4, Decimal("7.250")),
        (603, OUTSIDE): ("Eredivisie", 1, None, Decimal("7.250")),
    }  # no friendly, no line with another club
    after = [count(session, m) for m in (Player, Competition)], shown_players(session)
    assert after == before


def test_cut_or_failed_answers_keep_the_last_good_lines(session, monkeypatch):
    run(session, monkeypatch, [ANSWER])
    good, at = stored(session), session.get(LineupTeamSync, (SMALL, SEASON)).synced_at
    force = {"team": str(SMALL)}
    short_first = [ANSWER, [entry(604, (SMALL, OUTSIDE, "Eredivisie", 1, 0))]]
    for pages, status in ((short_first, 200), ([[]], 200), ([ANSWER[1:]], 200), ([ANSWER], 500)):
        _, failure, _ = run(session, monkeypatch, pages, force, status=status)
        assert failure is not None, pages
        row = session.get(LineupTeamSync, (SMALL, SEASON))
        assert stored(session) == good and row.synced_at == at
        assert row.failed_at is not None and row.failure
    run(session, monkeypatch, [ANSWER], force)
    assert session.get(LineupTeamSync, (SMALL, SEASON)).failed_at is None


def test_a_failed_team_waits_for_the_next_day_after_the_others(session):
    add_match(session, MATCH + 1, OTHER, BIG, blocks=[lineup(OTHER, 701)])
    now = datetime(2026, 12, 10, 3, tzinfo=UTC)
    targets = records.target_teams(session, SEASON)
    assert targets == {SMALL: 1, OTHER: 1}
    assert records.due_teams(session, SEASON, targets, now) == [SMALL, OTHER]
    records.mark_lineup_team_failed(session, SMALL, SEASON, now, "x")
    session.flush()
    assert records.due_teams(session, SEASON, targets, now) == [OTHER]
    assert records.due_teams(session, SEASON, targets, now + timedelta(days=1)) == [OTHER, SMALL]


def test_one_refresh_48_hours_after_a_finish_is_first_seen(session):
    now = datetime(2026, 12, 10, 3, tzinfo=UTC)

    def look(at):
        targets = records.target_teams(session, SEASON)
        records.note_finishes(session, SEASON, targets, at)
        session.flush()
        return records.due_teams(session, SEASON, targets, at), targets

    def save(at, targets):
        lines = records.parse_lineup_team(
            [{"response": ANSWER, "paging": {"current": 1, "total": 1}}], SMALL, SEASON
        )
        records.save_lineup_team(session, SMALL, SEASON, lines, targets[SMALL], at)
        session.flush()

    due, targets = look(now)
    assert due == [SMALL]
    save(now, targets)
    assert look(now + timedelta(days=60))[0] == []  # nothing new finished
    # A match played long ago but stored only now: the time it is seen counts, not kickoff.
    add_match(session, MATCH + 1, SMALL, BIG, blocks=[], kickoff=now - timedelta(days=20))
    seen = now + timedelta(days=1)
    assert look(seen)[0] == []
    assert look(seen + timedelta(hours=47))[0] == []
    # Another finish seen in between does not push the first one back.
    add_match(session, MATCH + 2, SMALL, BIG, blocks=[], kickoff=now)
    assert look(seen + timedelta(hours=47, minutes=30))[0] == []
    due, targets = look(seen + timedelta(hours=48))
    assert due == [SMALL]
    save(seen + timedelta(hours=48), targets)
    # That read may not have the second match yet: it gets its own 48 hours, once.
    assert look(seen + timedelta(hours=49))[0] == []
    due, targets = look(seen + timedelta(hours=95, minutes=30))
    assert due == [SMALL]
    save(seen + timedelta(hours=95, minutes=30), targets)
    assert look(seen + timedelta(days=90))[0] == []


def test_an_empty_season_waits_30_days_or_a_new_finish(session, monkeypatch):
    # The provider counts an empty answer as page 1 of 0 or of 1.
    _, failure, _ = run(session, monkeypatch, [[]])
    row = session.get(LineupTeamSync, (SMALL, SEASON))
    assert failure is None and row.row_count == 0 and row.failed_at is None
    targets, at = records.target_teams(session, SEASON), row.synced_at
    assert records.due_teams(session, SEASON, targets, at + timedelta(days=29)) == []
    assert records.due_teams(session, SEASON, targets, at + timedelta(days=30)) == [SMALL]
    records.note_finishes(session, SEASON, {SMALL: 2}, at)
    assert records.due_teams(session, SEASON, {SMALL: 2}, at + timedelta(hours=47)) == []
    assert records.due_teams(session, SEASON, {SMALL: 2}, at + timedelta(hours=48)) == [SMALL]


@pytest.fixture
def capped(session, monkeypatch):
    """The real day counter, committing on connections of its own as in production, in a
    throw-away schema that the test's session reads too."""
    schema = f"kicktab_test_{uuid4().hex[:12]}"
    with get_engine().begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
        conn.execute(
            text(
                f"CREATE TABLE {schema}.lineup_record_days"
                " (day date PRIMARY KEY, used int NOT NULL DEFAULT 0)"
            )
        )
    engine = create_engine(get_engine().url, poolclass=NullPool)

    @event.listens_for(engine, "begin")
    def _path(conn):
        conn.exec_driver_sql(f"SET LOCAL search_path TO {schema}")

    session.execute(text(f"SET LOCAL search_path TO {schema}, public"))

    def make(cap):
        monkeypatch.setattr(settings, "lineup_records_daily_limit", cap)
        return records.DailyCapQuota(MemoryQuota(10_000), lambda: engine, cap)

    make.engine = engine
    try:
        yield make
    finally:
        session.close()
        session.get_bind().rollback()  # it has read the schema that is dropped now
        with get_engine().begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))


def test_the_daily_limit_covers_retries_and_reruns_and_the_rest_follows(
    session, monkeypatch, capped
):
    add_match(session, MATCH + 1, OTHER, BIG, blocks=[lineup(OTHER, 701)])
    other = [entry(701, (OTHER, OUTSIDE, "Eredivisie", 3, 0))]
    # Limit 1: the first team's only page; the second team's request is not sent.
    calls, failure, ctx = run(session, monkeypatch, [ANSWER], quota=capped(1))
    assert len(calls) == 1 and failure is None
    assert ctx.recorded == {"targets": 2, "saved": 1, "left": 1}
    row = session.get(LineupTeamSync, (OTHER, SEASON))
    assert row is None  # not a failure of the team: it stays due
    # The same day again: nothing more is sent.
    calls, failure, ctx = run(session, monkeypatch, [other], quota=capped(1))
    assert calls == [] and failure is None and ctx.recorded["left"] == 1
    assert session.scalar(select(func.sum(LineupRecordDay.used))) == 1
    # Retries count too: a server error is tried again until the limit, never past it.
    calls, _, _ = run(session, monkeypatch, [other], quota=capped(3), status=500)
    assert len(calls) == 2 and session.scalar(select(func.sum(LineupRecordDay.used))) == 3
    # The next day goes on with the team that was left.
    with capped.engine.begin() as conn:
        conn.execute(text("UPDATE lineup_record_days SET day = day - 1"))
    session.execute(delete(LineupTeamSync).where(LineupTeamSync.team_id == OTHER))
    calls, failure, _ = run(session, monkeypatch, [other], quota=capped(3))
    assert failure is None and [c["team"] for c in calls] == [str(OTHER)]


def test_midnight_between_the_own_limit_and_the_budget_counts_the_new_day(
    session, monkeypatch, capped
):
    today = session.scalar(text("SELECT (clock_timestamp() AT TIME ZONE 'UTC')::date"))
    tomorrow = today + timedelta(days=1)
    with capped.engine.begin() as conn:
        conn.execute(text("INSERT INTO lineup_record_days VALUES (:day, 999)"), {"day": tomorrow})
    # The own unit is still today's; the shared budget and the send slot are tomorrow's, which
    # has one request left.
    quota = capped(1000)
    quota._shared.today = lambda: tomorrow
    pages = [ANSWER, ANSWER]
    calls, failure, ctx = run(session, monkeypatch, pages, quota=quota)
    assert len(calls) == 1 and ctx.recorded["left"] == 1
    used = dict(session.execute(select(LineupRecordDay.day, LineupRecordDay.used)).all())
    assert used[tomorrow] == 1000
    assert quota._shared.total(tomorrow) == 2  # the refused one stays spent
    assert stored(session) == {}


def test_a_request_is_not_sent_after_the_day_it_was_counted_in(session, monkeypatch, capped):
    """The slot's grace or a slow ownership check may end after midnight: the new day's limit
    (full here) did not count that request, so it is not sent."""
    now = session.scalar(text("SELECT clock_timestamp()"))
    today = now.astimezone(UTC).date()
    with capped.engine.begin() as conn:
        conn.execute(
            text("INSERT INTO lineup_record_days VALUES (:day, 1000)"),
            {"day": today + timedelta(days=1)},
        )
    quota = capped(1000)
    clock = [0.0]
    quota._clock = lambda: clock[0]
    checks = []

    def slow_check():
        checks.append(1)
        if len(checks) == 2:  # the one right before sending
            clock[0] += 86_400

    calls, failure, ctx = run(session, monkeypatch, [ANSWER], quota=quota, guard=slow_check)
    assert calls == [] and failure is None and ctx.recorded["left"] == 1
    assert session.get(LineupTeamSync, (SMALL, SEASON)) is None  # it stays due
    used = dict(session.execute(select(LineupRecordDay.day, LineupRecordDay.used)).all())
    assert used == {today: 1, today + timedelta(days=1): 1000}


def test_nothing_is_sent_in_the_last_seconds_of_the_day(session, capped):
    quota = capped(10)
    clock = [0.0]
    quota._clock = lambda: clock[0]
    quota.check_day()  # nothing reserved yet
    now = session.scalar(text("SELECT clock_timestamp()")).astimezone(UTC)
    left = 86_400 - (now - now.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds()
    for seconds, sent in ((left - 10, True), (left - 4, False), (left + 0.03, False)):
        clock[0] = 0.0
        quota.reserve("scheduled")
        clock[0] = seconds
        if sent:
            quota.check_day()
        else:
            with pytest.raises(records.DayEnded):
                quota.check_day()


def test_the_switch_stops_scheduled_runs_only(session, monkeypatch):
    assert type(settings).model_fields["lineup_records_enabled"].default is False
    monkeypatch.setattr(settings, "lineup_records_enabled", False)
    assert job._precheck(session, {}) is False
    assert job._precheck(session, {"team": "1"}) and job._precheck(session, {"all": "1"})
    monkeypatch.setattr(settings, "lineup_records_enabled", True)
    assert job._precheck(session, {}) is True
    day = session.scalar(text("SELECT (clock_timestamp() AT TIME ZONE 'UTC')::date"))
    # Rolled back; the scheduled runs may already have a row for today.
    session.merge(LineupRecordDay(day=day, used=settings.lineup_records_daily_limit))
    session.flush()
    assert job._precheck(session, {}) is False


def test_only_target_teams_can_be_named(session, monkeypatch):
    calls, failure, _ = run(session, monkeypatch, [ANSWER], {"team": f"{SMALL},{BIG}"})
    assert calls == [] and str(BIG) in failure


# ---- season records of one player --------------------------------------------------------


def season_of(client, player, match=MATCH):
    return client.get(f"/api/v1/fixtures/{match}/players/{player}/season")


def add_lines(session, at=KICKOFF):
    session.add_all(
        [
            Player(id=601, name="P601"),
            LineupTeamStat(
                team_id=SMALL,
                season=SEASON,
                player_id=601,
                league_id=CUP,
                league_name="UCL",
                appearances=5,
                goals=2,
                synced_at=at,
            ),
            LineupTeamStat(
                team_id=SMALL,
                season=SEASON,
                player_id=601,
                league_id=OUTSIDE,
                league_name="Eredivisie",
                appearances=12,
                goals=4,
                synced_at=at - timedelta(days=1),
            ),
            LineupTeamStat(
                team_id=OTHER,
                season=SEASON,
                player_id=601,
                league_id=OUTSIDE + 1,
                league_name="Other club",
                appearances=9,
                synced_at=at,
            ),
            LineupTeamSync(team_id=SMALL, season=SEASON, synced_at=at),
        ]
    )
    session.flush()


def test_each_competition_comes_from_the_first_source_and_is_never_added_up(session, client):
    add_lines(session)
    session.add_all(
        [
            TeamPlayerStat(
                team_id=SMALL,
                season=SEASON,
                player_id=601,
                competition_id=CUP,
                appearances=6,
                goals=3,
                synced_at=KICKOFF,
            ),
            PlayerSeasonStat(
                team_id=SMALL,
                season=SEASON,
                player_id=601,
                competition_id=CUP,
                appearances=1,
                goals=0,
                raw={},
                synced_at=KICKOFF - timedelta(days=9),
            ),
        ]
    )
    session.flush()
    body = season_of(client, 601).json()
    assert body["data"]["status"] == "available" and body["data"]["partial"] is False
    lines = body["data"]["competitions"]
    assert [
        (x["competition"]["shortName"], x["appearances"], x["goals"], x["assists"]) for x in lines
    ] == [("Champions League", 6, 3, None), ("Eredivisie", 12, 4, None)]
    # The oldest success among the lines shown, not the unused source's.
    assert datetime.fromisoformat(body["meta"]["updatedAt"]) == KICKOFF - timedelta(days=1)


def test_league_lines_are_the_last_source(session, client):
    session.add(Player(id=601, name="P601"))
    session.flush()
    session.add(
        PlayerSeasonStat(
            team_id=SMALL,
            season=SEASON,
            player_id=601,
            competition_id=CUP,
            appearances=1,
            goals=0,
            raw={},
            synced_at=KICKOFF,
        )
    )
    session.flush()
    [line] = season_of(client, 601).json()["data"]["competitions"]
    assert (line["appearances"], line["goals"]) == (1, 0)


def test_the_reason_is_told_when_there_is_no_line(session, client):
    def answer(player):
        body = season_of(client, player).json()
        assert body["data"]["competitions"] == [] and body["meta"]["updatedAt"] is None
        return body["data"]["status"]

    assert answer(602) == "not_collected"
    session.add(LineupTeamSync(team_id=SMALL, season=SEASON, failed_at=KICKOFF, failure="x"))
    session.flush()
    assert answer(602) == "not_collected"  # only failures so far
    session.execute(delete(LineupTeamSync))
    session.add(TeamSync(team_id=SMALL, season=SEASON, kind="player_stats", synced_at=KICKOFF))
    session.flush()
    assert answer(602) == "no_team_records"
    # The team has played, yet a successful collection gave nothing at all.
    assert season_of(client, 602).json()["data"]["partial"] is True
    add_lines(session)
    assert answer(602) == "no_player_records"


def test_a_competition_without_any_record_is_partial(session, client):
    add_lines(session)
    session.execute(delete(LineupTeamStat).where(LineupTeamStat.league_id == CUP))
    data = season_of(client, 601).json()["data"]
    assert data["partial"] is True and len(data["competitions"]) == 1
    # A player without a line in what is collected may have one in the cup.
    data = season_of(client, 602).json()["data"]
    assert (data["status"], data["partial"]) == ("no_player_records", True)


def test_a_player_without_a_record_in_a_complete_season_has_none(session, client):
    add_lines(session)
    data = season_of(client, 602).json()["data"]
    assert (data["status"], data["partial"]) == ("no_player_records", False)


def test_only_players_of_this_lineup_are_answered(session, client):
    add_lines(session)
    for player in (603, 999):
        assert season_of(client, player).status_code == 404
    assert season_of(client, 601, MATCH + 50).status_code == 404
    assert season_of(client, 0).status_code == 422


# ---- match detail ------------------------------------------------------------------------


def test_a_missing_shirt_colour_comes_from_the_last_match_at_the_same_side(session, client):
    def colour():
        lineups = client.get(f"/api/v1/fixtures/{MATCH}/detail").json()["data"]["lineups"]["data"]
        found = {x["side"]: x["colors"] and x["colors"]["primary"] for x in lineups}
        return found["home"], found["away"]

    assert colour() == (None, None)
    # Away shirts of SMALL: the later valid one wins; home shirts and bad values do not count.
    for n, (home, away, code, days) in enumerate(
        (
            (BIG, SMALL, "111111", 1),
            (BIG, SMALL, "222222", 2),
            (SMALL, BIG, "333333", 3),
            (BIG, SMALL, "red", 4),
        ),
        1,
    ):
        add_match(
            session,
            MATCH + n,
            home,
            away,
            kickoff=KICKOFF + timedelta(days=days),
            blocks=[lineup(SMALL, 601, colors=code)],
        )
    assert colour() == (None, "#222222")
    stored_block = session.get(FixtureDetail, MATCH).lineups[1]
    assert stored_block["team"]["colors"] is None  # the stored record is not changed


def test_coach_names_need_a_confirmation_and_the_operator_wins(session, client):
    session.execute(delete(FixtureDetail).where(FixtureDetail.fixture_id == MATCH))
    session.add(
        FixtureDetail(
            fixture_id=MATCH,
            players=[],
            fetched_at=KICKOFF,
            fetched_status="finished",
            lineups=[
                lineup(BIG, 501, coach={"id": 7, "name": "M. Coach"}),
                lineup(SMALL, 601, coach={"id": 0, "name": "No Id"}),
            ],
        )
    )
    session.flush()

    def coaches():
        lineups = client.get(f"/api/v1/fixtures/{MATCH}/detail").json()["data"]["lineups"]["data"]
        return [x["coach"] for x in lineups]

    assert coaches() == ["M. Coach", "No Id"]
    wikidata = ConfirmedCoach(7, "M. Coach", "엠 코치", "wikidata", "Q1", "팀 일치")
    assert save_confirmed(session, wikidata, KICKOFF)
    session.flush()
    assert coaches() == ["엠 코치", "No Id"]
    assert save_confirmed(session, ConfirmedCoach(7, "M. Coach", "마 코치", "operator"), KICKOFF)
    assert not save_confirmed(session, wikidata, KICKOFF)
    session.flush()
    assert coach_names_ko(session, [7, 0, None]) == {7: "마 코치"}
    assert count(session, CoachNameKo) == 1


def test_a_lineup_without_the_coach_id_borrows_a_nearby_one_or_matches_the_name(session, client):
    from app.services.coach_names import save_ai_coach
    from app.services.name_ko import AiName

    day = timedelta(days=1)
    add_match(session, MATCH + 1, BIG, OTHER, kickoff=KICKOFF - 4 * day,
              blocks=[lineup(BIG, 501, coach={"id": 7, "name": "M. Coach"}),
                      lineup(OTHER, 701, coach={"id": 0, "name": "René Wägner"})])
    add_match(session, MATCH + 2, OTHER, SMALL, kickoff=KICKOFF + 30 * day,
              blocks=[lineup(OTHER, 701, coach={"id": 9, "name": "S. Far"}),
                      lineup(SMALL, 601, coach={"id": 8, "name": "Late Coach"})])
    session.execute(delete(FixtureDetail).where(FixtureDetail.fixture_id == MATCH))
    session.add(FixtureDetail(
        fixture_id=MATCH, players=[], fetched_at=KICKOFF, fetched_status="finished",
        lineups=[lineup(BIG, 501, coach={"id": 0, "name": None}), lineup(SMALL, 601)],
    ))
    session.flush()
    for coach in (ConfirmedCoach(7, "M. Coach", "엠 코치", "operator"),
                  ConfirmedCoach(5, "Rene Wagner", "르네 바그너", "operator")):
        save_confirmed(session, coach, KICKOFF)
    session.flush()

    def coaches(fixture):
        data = client.get(f"/api/v1/fixtures/{fixture}/detail").json()["data"]["lineups"]["data"]
        return [x["coach"] for x in data]

    # No name and no id: the lineup before alone does not tell who it was.
    assert coaches(MATCH) == [None, None]
    # A name without an id: the stored name with the same first and last word, accents ignored.
    assert coaches(MATCH + 1) == ["엠 코치", "르네 바그너"]
    stored = session.get(FixtureDetail, MATCH).lineups[0]["coach"]
    assert stored == {"id": 0, "name": None}  # the stored record is not changed

    # A nearby lineup lends its id only to the same person, never by surname alone (N3).
    session.execute(delete(FixtureDetail).where(FixtureDetail.fixture_id == MATCH))
    session.add(FixtureDetail(
        fixture_id=MATCH, players=[], fetched_at=KICKOFF, fetched_status="finished",
        lineups=[lineup(BIG, 501, coach={"id": None, "name": "Mark Coach"}),
                 lineup(SMALL, 601, coach={"id": None, "name": "Alex Late"})],
    ))
    add_match(session, MATCH + 3, SMALL, BIG, kickoff=KICKOFF + 2 * day,
              blocks=[lineup(SMALL, 601, coach={"id": 8, "name": "John Late"})])
    session.flush()
    save_confirmed(session, ConfirmedCoach(8, "John Late", "존 레이트", "operator"), KICKOFF)
    session.flush()
    assert coaches(MATCH) == ["엠 코치", "Alex Late"]  # 'M. Coach' = 'Mark Coach'

    # The names one coach has: operator > wikidata > ai, the name by id on a tie (N3).
    item = AiName(id=11, ko="에이아이 바그너", confidence="high", known_usage=False, note="")
    save_ai_coach(session, 11, "Vitor Matos", item, 4, KICKOFF)
    add_match(session, MATCH + 4, OTHER, SMALL, kickoff=KICKOFF + 90 * day,
              blocks=[lineup(OTHER, 701, coach={"id": None, "name": "Vítor Matos"}),
                      lineup(SMALL, 601, coach={"id": 0, "name": "Nobody Named"})])
    session.flush()
    assert coaches(MATCH + 4) == ["에이아이 바그너", "Nobody Named"]  # AI by id only
    save_operator_by_name(session, "Vitor Matos", "비토르 마투스", KICKOFF)
    session.flush()
    assert coaches(MATCH + 4) == ["비토르 마투스", "Nobody Named"]  # operator by name wins
    # An id with no Korean name: the name kept by name is shown.
    session.execute(delete(CoachNameKo).where(CoachNameKo.coach_id == 11))
    session.flush()
    assert coaches(MATCH + 4) == ["비토르 마투스", "Nobody Named"]
    # A lineup that gives the id keeps the name by id only.
    add_match(session, MATCH + 5, OTHER, SMALL, kickoff=KICKOFF + 120 * day,
              blocks=[lineup(OTHER, 701, coach={"id": 12, "name": "Vitor Matos"})])
    assert coaches(MATCH + 5)[0] == "Vitor Matos"


def test_a_lineup_without_a_coach_shows_the_one_around_it(session, client):
    from app.models.team_detail import TeamCoach

    day = timedelta(days=1)
    session.execute(delete(FixtureDetail).where(FixtureDetail.fixture_id == MATCH))
    session.add(FixtureDetail(
        fixture_id=MATCH, players=[], fetched_at=KICKOFF, fetched_status="finished",
        lineups=[lineup(BIG, 501, coach={"id": 0, "name": None}), lineup(SMALL, 601)],
    ))
    save_confirmed(session, ConfirmedCoach(7, "M. Coach", "엠 코치", "operator"), KICKOFF)
    session.flush()

    def shown():
        data = client.get(f"/api/v1/fixtures/{MATCH}/detail").json()["data"]["lineups"]["data"]
        return [x["coach"] for x in data]

    def around(n, days, coach):
        add_match(session, MATCH + n, BIG, OTHER, kickoff=KICKOFF + days * day,
                  blocks=[lineup(BIG, 501, coach=coach)])
        session.flush()

    # The team page alone, or a lineup too long ago, proves nothing.
    session.add(TeamCoach(team_id=BIG, coach_id=7, name="M. Coach", synced_at=KICKOFF))
    around(1, -20, {"id": 7, "name": "M. Coach"})
    assert shown() == [None, None]
    # The lineup before and the team page name one person; the other team stays without.
    around(2, -4, {"id": 7, "name": "M. Coach"})
    assert shown() == ["엠 코치", None]
    # A nearer lineup without a coach is passed over.
    around(3, -2, {"id": 0, "name": None})
    assert shown() == ["엠 코치", None]
    # The lineup after decides over the team page: another coach, nobody is shown ...
    around(4, 10, {"id": 9, "name": "New Coach"})
    assert shown() == [None, None]
    # ... as is a nearer one whose other id fits by an initial only (Codex N4) ...
    around(5, 6, {"id": 70, "name": "Mark Coach"})
    assert shown() == [None, None]
    # ... and one naming the same person: shown again.
    around(6, 3, {"id": 7, "name": "Mark Coach"})
    assert shown() == ["엠 코치", None]
    stored = session.get(FixtureDetail, MATCH).lineups[0]["coach"]
    assert stored == {"id": 0, "name": None}  # the stored record is not changed


def test_an_operators_name_committed_meanwhile_is_kept():
    """The write decides: a Wikidata run that began before the operator's name was committed."""
    schema = f"kicktab_test_{uuid4().hex[:12]}"
    admin = create_engine(get_engine().url, poolclass=NullPool)
    with admin.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
        conn.execute(
            text(f"CREATE TABLE {schema}.coach_names_ko (LIKE public.coach_names_ko INCLUDING ALL)")
        )
    engine = create_engine(get_engine().url, poolclass=NullPool)

    @event.listens_for(engine, "begin")
    def _path(conn):
        conn.exec_driver_sql(f"SET LOCAL search_path TO {schema}")

    wikidata = ConfirmedCoach(7, "M. Coach", "엠 코치", "wikidata", "Q1", "팀 일치")
    try:
        with Session(engine) as first:
            save_confirmed(first, wikidata, KICKOFF)
            first.commit()
        with Session(engine) as late, Session(engine) as operator:
            assert late.get(CoachNameKo, 7).source == "wikidata"  # read before the operator
            operator_name = ConfirmedCoach(7, "M. Coach", "마 코치", "operator")
            assert save_confirmed(operator, operator_name, KICKOFF)
            operator.commit()
            assert not save_confirmed(late, wikidata, KICKOFF)
            late.commit()
        with Session(engine) as after:
            assert coach_names_ko(after, [7]) == {7: "마 코치"}
    finally:
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))


@pytest.mark.parametrize("paging", [{"current": 3, "total": 1}, {"total": 1}, {}, None])
def test_an_empty_page_that_is_not_the_first_is_refused(paging):
    with pytest.raises(IncompleteData):
        records.parse_lineup_team([{"paging": paging, "response": []}], SMALL, SEASON)
    for total in (True, False, 1.0, "1", None):
        odd = [{"paging": {"current": 1, "total": total}, "response": []}]
        with pytest.raises(IncompleteData):
            records.parse_lineup_team(odd, SMALL, SEASON)
    for total in (0, 1):
        first = [{"paging": {"current": 1, "total": total}, "response": []}]
        assert records.parse_lineup_team(first, SMALL, SEASON) == []
