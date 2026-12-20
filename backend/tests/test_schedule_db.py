"""Chat 03 behaviour against the dev database (opt-in, always rolled back).

Run: KICKTAB_DB_TESTS=1 uv run python -m pytest tests/test_schedule_db.py
Needs the reference job to have loaded competitions and five-league teams.
"""

import os
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.kst import kst_today
from app.models.fixture import Fixture
from app.models.match_detail import FixtureDetail, FixtureEvent
from app.models.reference import CompetitionSeason
from app.providers.api_football import ApiFootballClient
from app.providers.api_quota import MemoryQuota
from app.services.fixtures import (
    collection_period,
    expire_unconfirmed_live,
    fixtures_on,
    live_targets,
    needs_live_sync,
    next_for_teams,
    overlaps,
    schedule_period,
    upsert_fixtures,
)
from app.services.match_detail import (
    detail_fetch_due,
    ensure_records,
    goal_recheck_targets,
    needs_final_records,
    store_fixture_records,
    without_lost_blocks,
)
from app.services.reference import managed_seasons
from app.services.team_search import search_teams
from app.sync import fixtures as fixture_jobs
from app.sync.fixtures import sync_fixtures
from app.sync.registry import JobContext, JobPartialFailure

pytestmark = pytest.mark.skipif(
    os.environ.get("KICKTAB_DB_TESTS") != "1",
    reason="opt-in: set KICKTAB_DB_TESTS=1 to run against the dev database (rolled back)",
)

CITY, ARSENAL, MADRID = 50, 42, 541
BASE_ID = 990_000_000


@pytest.fixture
def session():
    from app.db.session import get_engine

    with get_engine().connect() as connection:
        transaction = connection.begin()
        try:
            yield Session(bind=connection, join_transaction_mode="create_savepoint")
        finally:
            transaction.rollback()


def item(fid, kickoff, short, home=CITY, away=ARSENAL, goals=(None, None), elapsed=None,
         penalty=(None, None), league=39):
    return {
        "fixture": {
            "id": BASE_ID + fid,
            "timestamp": int(kickoff.timestamp()),
            "status": {"short": short, "long": short, "elapsed": elapsed},
            "venue": {"name": "Test", "city": "Test"},
        },
        "league": {"id": league, "season": 2026, "round": "R1"},
        "teams": {
            "home": {"id": home, "name": "H", "logo": None},
            "away": {"id": away, "name": "A", "logo": None},
        },
        "goals": {"home": goals[0], "away": goals[1]},
        "score": {"penalty": {"home": penalty[0], "away": penalty[1]}},
    }


def test_schedule_by_kst_date_status_and_postponement(session):
    now = datetime.now(UTC)
    # 2026-11-xx 19:30 UTC = next day 04:30 KST: grouped under the KST date.
    day = kst_today() + timedelta(days=20)
    kickoff = datetime(day.year, day.month, day.day, 19, 30, tzinfo=UTC) - timedelta(days=1)
    upsert_fixtures(
        session,
        [
            item(1, kickoff, "NS"),
            item(2, kickoff + timedelta(minutes=5), "Canc", goals=(0, 0)),
            item(3, kickoff + timedelta(minutes=10), "PEN", goals=(1, 1), penalty=(4, 2)),
            item(4, kickoff + timedelta(minutes=15), "PST"),
        ],
        now,
    )
    session.flush()
    rows, updated = fixtures_on(session, day)
    mine = {m.id - BASE_ID: m for m in rows if m.id > BASE_ID}
    assert mine[1].status == "scheduled" and mine[1].kickoff_date_kst == day
    assert mine[2].status == "cancelled" and mine[2].score.home is None  # no 0:0
    assert (mine[3].finish_type, mine[3].score.penalty_home, mine[3].score.penalty_away) == (
        "pen", 4, 2,
    )
    assert mine[4].status == "postponed" and mine[4].time_confirmed is False
    assert mine[1].home.name_ko == "맨체스터 시티" and mine[1].home.detail_available is True
    assert updated == now

    # Rescheduled: same id, new date, shown once on the new date only (LIVE-002).
    upsert_fixtures(session, [item(4, kickoff + timedelta(days=2), "NS")], now)
    session.flush()
    old_day = {m.id for m in fixtures_on(session, day)[0]}
    new_day = {m.id for m in fixtures_on(session, day + timedelta(days=2))[0]}
    assert BASE_ID + 4 not in old_day and BASE_ID + 4 in new_day


def test_favorite_schedule_live_first_and_no_duplicate(session):
    now = datetime.now(UTC)
    upsert_fixtures(
        session,
        [
            item(11, now + timedelta(days=30), "NS", home=CITY, away=ARSENAL),
            item(12, now + timedelta(days=31), "NS", home=ARSENAL, away=MADRID),
            item(13, now - timedelta(minutes=40), "2H", home=MADRID, away=CITY, goals=(1, 0),
                 elapsed=63, league=2),
        ],
        now,
    )
    session.flush()
    # Only our synthetic fixtures are guaranteed; ignore real upcoming matches.
    teams, matches, _ = next_for_teams(session, [CITY, ARSENAL, MADRID], now)
    assert [t.id for t in teams] == [CITY, ARSENAL, MADRID]
    ids = [m.id for m in matches]
    assert len(ids) == len(set(ids))
    assert matches[0].status == "live" and matches[0].elapsed == 63


def test_team_search_aliases(session):
    names = [t.name_ko for t in search_teams(session, "맨시티")]
    assert names[0] == "맨체스터 시티"
    assert search_teams(session, "Man City")[0].id == CITY
    ambiguous = {t.name_ko for t in search_teams(session, "레알")}
    assert {"레알 마드리드", "레알 베티스", "레알 소시에다드"} <= ambiguous
    assert search_teams(session, "존재하지않는팀이름") == []


def test_fixtures_job_keeps_data_and_marks_failed_competition(session, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("league") == "39":
            return httpx.Response(200, json={"errors": {"requests": "fail"}, "response": []})
        return httpx.Response(200, json={"errors": [], "response": [], "results": 0})

    def fake_client(self, **_):
        client = ApiFootballClient(
            SecretStr("test"),
            transport=httpx.MockTransport(handler),
            quota=MemoryQuota(1000),
        )
        self._clients.append(client)
        return client

    monkeypatch.setattr(JobContext, "api_football", fake_client)
    before = session.execute(text("SELECT count(*) FROM fixtures WHERE competition_id = 39"))
    count_before = before.scalar()
    ctx = JobContext(session=session, params={})
    with pytest.raises(JobPartialFailure) as caught:
        sync_fixtures(ctx)
    assert "39" in str(caught.value)
    epl = session.scalar(
        select(CompetitionSeason).where(
            CompetitionSeason.competition_id == 39, CompetitionSeason.season == 2026
        )
    )
    assert epl.fixtures_failed_at is not None
    after = session.execute(text("SELECT count(*) FROM fixtures WHERE competition_id = 39"))
    assert after.scalar() == count_before  # a failure never deletes stored matches
    assert ctx.api_requests == len(period_rows(session))


def period_rows(session):
    """One schedule request per managed competition season that can play in the collection
    period (not the longer display period)."""
    start, end = collection_period(session).bounds()
    return [
        row for season in managed_seasons()
        for row in session.scalars(
            select(CompetitionSeason).where(
                CompetitionSeason.season == season, CompetitionSeason.availability == "available"
            )
        )
        if overlaps(row, start, end)
    ]


@pytest.fixture
def record_answers(session):
    now = datetime.now(UTC)
    kickoff = now - timedelta(hours=1)
    stored = item(101, kickoff, "2H")
    stored.update(
        events=[{"type": "Goal", "time": {"elapsed": 44}}],
        statistics=[{"team": {"id": CITY}}],
        lineups=[],
        players=[],
    )
    store_fixture_records(session, [stored], now - timedelta(minutes=15))
    upsert_fixtures(session, [item(101, kickoff, "FT")], now)
    broken = item(101, kickoff, "FT", away=CITY)
    broken.update(events=[], statistics=[], lineups=[], players=[])
    good = item(102, kickoff, "FT", goals=(2, 1))
    good.update(events=[{"type": "Goal", "time": {"elapsed": 55}}],
                statistics=[], lineups=[], players=[])
    return now, stored, broken, good


def _records_client(respond):
    return ApiFootballClient(
        SecretStr("test"),
        transport=httpx.MockTransport(respond),
        quota=MemoryQuota(1000),
    )


def _event_minutes(session, fixture_id):
    return list(session.scalars(
        select(FixtureEvent.elapsed)
        .where(FixtureEvent.fixture_id == fixture_id)
        .order_by(FixtureEvent.seq)
    ))


@pytest.mark.parametrize("recovers", [True, False])
def test_live_sync_rechecks_rejected_fixture_by_id(session, monkeypatch, record_answers, recovers):
    _, stored, broken, good = record_answers
    bad_id, good_id = BASE_ID + 101, BASE_ID + 102
    calls = []

    def respond(request):
        assert request.url.path == "/fixtures"
        by_id = request.url.params.get("ids")
        calls.append(by_id)
        if by_id is None:
            # An invalid later copy of the good fixture must not wipe its valid detail either.
            bad_copy = {**good, "teams": broken["teams"], "events": []}
            response = [broken, good, bad_copy]
        else:
            response = [{**stored, "fixture": {
                **stored["fixture"], "status": {"short": "FT"},
            }}] if recovers else [broken]
        return httpx.Response(200, json={"errors": [], "response": response})

    monkeypatch.setattr(fixture_jobs, "live_targets", lambda *_: [bad_id, good_id])
    with _records_client(respond) as client:
        monkeypatch.setattr(JobContext, "api_football", lambda *args: client)
        ctx = JobContext(session=session, params={})
        if recovers:
            fixture_jobs.sync_live(ctx)
        else:
            with pytest.raises(JobPartialFailure, match=str(bad_id)):
                fixture_jobs.sync_live(ctx)

    assert calls == [None, str(bad_id)]
    assert _event_minutes(session, bad_id) == [44]
    assert _event_minutes(session, good_id) == [55]
    assert session.get(Fixture, bad_id).away_team_id == ARSENAL
    assert session.get(FixtureDetail, bad_id).fetched_status == ("finished" if recovers else "live")


@pytest.mark.parametrize("source", ["final_job", "on_demand"])
def test_rejected_fixture_keeps_records_and_remains_retryable(
    session, monkeypatch, record_answers, source
):
    now, stored, broken, good = record_answers
    bad_id, good_id = BASE_ID + 101, BASE_ID + 102
    lookup_key = "ids" if source == "final_job" else "id"
    lookup = f"{bad_id}-{good_id}" if source == "final_job" else str(bad_id)

    def respond(request):
        assert request.url.path == "/fixtures"
        assert request.url.params[lookup_key] == lookup
        response = [broken, good] if source == "final_job" else [broken]
        return httpx.Response(200, json={"errors": [], "response": response})

    if source == "final_job":
        monkeypatch.setattr(fixture_jobs, "final_record_targets", lambda *_: [bad_id, good_id])
        with _records_client(respond) as client:
            monkeypatch.setattr(JobContext, "api_football", lambda *args: client)
            with pytest.raises(JobPartialFailure, match=f"Failed fixtures: {bad_id}$"):
                fixture_jobs.sync_final_records(JobContext(session=session, params={}))
        assert _event_minutes(session, good_id) == [55]
        assert session.get(FixtureDetail, good_id).fetched_status == "finished"
    else:
        ensure_records(session, session.get(Fixture, bad_id), now, lambda: _records_client(respond))

    row = session.get(FixtureDetail, bad_id)
    assert row.statistics == stored["statistics"]
    assert row.fetched_status == "live"
    assert row.fetched_at == now - timedelta(minutes=15)
    assert row.last_failed_at is not None
    assert _event_minutes(session, bad_id) == [44]
    assert detail_fetch_due(session.get(Fixture, bad_id), row, now + timedelta(minutes=11))


def _goal(minute, player, team=CITY):
    return {"type": "Goal", "detail": "Normal Goal", "time": {"elapsed": minute},
            "team": {"id": team}, "player": {"id": player, "name": f"P{player}"}}


def _final(n, kickoff, events, goals=(2, 1), **blocks):
    row = item(n, kickoff, "FT", goals=goals)
    row.update(events=events, statistics=[], lineups=[], players=[], **blocks)
    return row


def test_goals_that_differ_from_the_score_are_read_again(session, monkeypatch):
    """1557524 (2026-12-20): the provider took a 90+5' goal back after the final read."""
    now = datetime.now(UTC)
    kickoff = now - timedelta(hours=6)
    good = [_goal(42, 1), _goal(76, 1), _goal(86, 2, ARSENAL)]
    store_fixture_records(session, [
        _final(111, kickoff, [*good, _goal(90, 3)]),  # one goal too many
        _final(112, kickoff, good),  # adds up
        _final(113, kickoff, []),  # no timeline: not covered
        _final(114, now - timedelta(days=3), [*good, _goal(90, 3)]),  # outside the window
    ], now - timedelta(hours=4))
    ours = {BASE_ID + n for n in (111, 112, 113, 114)}
    wrong = BASE_ID + 111
    session.flush()
    assert ours & set(goal_recheck_targets(session, now)) == {wrong}
    assert not ours & set(goal_recheck_targets(session, now - timedelta(hours=2)))
    assert needs_final_records(session, now)

    keyless = _final(111, kickoff, good)
    del keyless["players"]
    answers = [[keyless], [_final(111, kickoff, good)]]
    monkeypatch.setattr(fixture_jobs, "final_record_targets", lambda *_: [])
    monkeypatch.setattr(fixture_jobs, "goal_recheck_targets", lambda *_: [wrong])

    def respond(request):
        assert request.url.params["ids"] == str(wrong)
        return httpx.Response(200, json={"errors": [], "response": answers.pop(0)})

    with _records_client(respond) as client:
        monkeypatch.setattr(JobContext, "api_football", lambda *args: client)
        # An answer without a block keeps the stored record and waits for the next round.
        with pytest.raises(JobPartialFailure, match=str(wrong)):
            fixture_jobs.sync_final_records(JobContext(session=session, params={}))
        assert _event_minutes(session, wrong) == [42, 76, 86, 90]
        assert wrong not in goal_recheck_targets(session, now + timedelta(hours=2))
        assert wrong in goal_recheck_targets(session, now + timedelta(hours=4))
        fixture_jobs.sync_final_records(JobContext(session=session, params={}))
    assert _event_minutes(session, wrong) == [42, 76, 86]
    assert wrong not in goal_recheck_targets(session, now + timedelta(hours=4))


def test_reread_answer_that_would_lose_records_is_refused(session):
    now = datetime.now(UTC)
    kickoff = now - timedelta(hours=6)
    both = [{"team": {"id": CITY}}, {"team": {"id": ARSENAL}}]
    stored = _final(115, kickoff, [_goal(42, 1), _goal(90, 3)], goals=(1, 0))
    stored["statistics"] = both
    only_goal = _final(116, kickoff, [_goal(42, 1)], goals=(0, 0))
    with_card = _final(117, kickoff, [_goal(42, 1), {**_goal(50, 2), "type": "Card"}], goals=(0, 0))
    store_fixture_records(session, [stored, only_goal, with_card], now - timedelta(hours=4))
    session.flush()
    ids = {BASE_ID + n for n in (115, 116, 117)}

    def kept(answer, rechecked=ids):
        return bool(without_lost_blocks(session, [answer], rechecked))

    good = {**stored, "events": [_goal(42, 1)]}
    assert kept(good)
    for key in ("events", "statistics", "lineups", "players"):
        assert not kept({k: v for k, v in good.items() if k != key})
        assert not kept({**only_goal, key: None})
    assert not kept({**good, "statistics": both[:1]})  # one side lost
    assert not kept({**good, "events": []})
    assert kept({**good, "statistics": []}, rechecked=set())  # only re-reads are held back
    # 0-0: an empty timeline takes back the only event, a goal; a lost card is refused.
    assert kept({**only_goal, "events": []})
    assert not kept({**with_card, "events": []})


def _at(day, hour=12, minute=0):  # 12:00 UTC = 21:00 KST the same calendar day
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)


def _after_every_stored_match(session, days):
    """A day far enough after every stored match that only test rows shape the period."""
    last = session.scalar(select(func.max(Fixture.kickoff_date_kst))) or kst_today()
    return max(last, kst_today()) + timedelta(days=days)


def test_periods_three_past_match_days_today_and_all_or_twenty_eight_ahead(session):
    now = datetime.now(UTC)
    today = _after_every_stored_match(session, 60)
    yesterday = today - timedelta(days=1)
    rows = [
        # KST midnight: 14:59 UTC is still yesterday in Korea, 15:00 UTC is already today.
        item(41, _at(yesterday, 14, 59), "FT"),
        item(42, _at(yesterday, 15), "NS"),
        item(43, _at(today - timedelta(days=2)), "FT"),
        item(44, _at(today - timedelta(days=3)), "Canc"),  # a cancelled match is no match day
        item(45, _at(today - timedelta(days=5)), "FT"),
        item(46, _at(today - timedelta(days=9)), "FT"),  # fourth past match day: left out
        item(47, _at(today - timedelta(days=2), 13), "FT"),  # same day twice counts once
    ]
    rows += [item(50 + n, _at(today + timedelta(days=n)), "NS") for n in range(1, 30)]
    # A far round (e.g. a later-announced knockout date) and a cancelled far match.
    rows += [item(90, _at(today + timedelta(days=120)), "NS")]
    rows += [item(91, _at(today + timedelta(days=150)), "Canc")]
    upsert_fixtures(session, rows, now)
    session.flush()

    past = (today - timedelta(days=5), today - timedelta(days=2), yesterday)
    ahead = [today + timedelta(days=n) for n in range(1, 30)]

    # Display: every stored match day ahead, to the last one (cancelled days still left out).
    period = schedule_period(session, today)
    assert period.dates == (*past, today, *ahead, today + timedelta(days=120))
    assert period.bounds() == (today - timedelta(days=5), today + timedelta(days=120))

    # Collection: the same start, cut after 28 match days (the 29th and the far day left out).
    near = collection_period(session, today)
    assert near.dates == (*past, today, *ahead[:28])
    assert near.bounds() == (today - timedelta(days=5), today + timedelta(days=28))

    # A day without a match: no "today" entry, and the range still includes today.
    later = today + timedelta(days=40)
    empty = schedule_period(session, later)
    assert later not in empty.dates
    assert empty.dates[:3] == (today + timedelta(days=27), today + timedelta(days=28),
                               today + timedelta(days=29))
    assert empty.end == today + timedelta(days=120)
    after = today + timedelta(days=130)
    gone = collection_period(session, after)
    assert len(gone.dates) == 3 and gone.end == today + timedelta(days=120)
    assert gone.bounds()[1] == after


def test_team_schedule_covers_the_common_period(session):
    from app.services.fixtures import team_schedule

    now = datetime.now(UTC)
    start, end = schedule_period(session).bounds()
    upsert_fixtures(
        session,
        [
            item(21, _at(start - timedelta(days=1)), "FT", goals=(1, 0)),
            item(22, _at(start), "NS"),  # first day of the period: in
            item(23, _at(end), "NS", league=2),  # last day: in
            item(24, _at(end + timedelta(days=1)), "NS"),
        ],
        now,
    )
    session.flush()
    team, matches, _ = team_schedule(session, CITY, start, end)
    mine = [m.id - BASE_ID for m in matches if m.id > BASE_ID]
    assert team.id == CITY and mine == [22, 23]
    assert all(start <= m.kickoff_date_kst <= end for m in matches)
    assert [m.kickoff_at for m in matches] == sorted(m.kickoff_at for m in matches)


def test_availability_keeps_uncovered_dates_separate_from_stored_games(session):
    from app.services.fixtures import fixture_availability

    now = datetime.now(UTC)
    # A month after every stored match (any competition, any season): no real game is on
    # these days, whatever the collected schedule holds (the whole season is stored since 05).
    day = _after_every_stored_match(session, 30)
    covered = day + timedelta(days=1)
    row = session.get(CompetitionSeason, (39, 2026))
    row.fixtures_window_start = row.fixtures_window_end = covered
    row.fixtures_synced_at = now
    row.fixtures_failed_at = None
    # Outside the hourly job's window the whole-season load decides: its last run failed.
    row.season_fixtures_failed_at = now
    row.end_date = covered  # the season still plays then (dates after every stored match)
    kickoff = datetime(day.year, day.month, day.day, 12, tzinfo=UTC)
    upsert_fixtures(session, [item(31, kickoff, "NS")], now)
    session.flush()
    first, second = fixture_availability(session, [day, covered])
    assert 39 in first[1] and 39 in first[2]  # a stored game cannot prove full coverage
    assert 39 not in second[1] and 39 not in second[2]  # the job confirmed it empty
    # Once the season load succeeds again, the day outside the job window is confirmed too.
    row.season_fixtures_synced_at = now + timedelta(seconds=1)
    session.flush()
    assert 39 not in fixture_availability(session, [day])[0][2]


def test_news_cap_applies_before_badge_filter_and_cursor(session):
    from app.models.news import NewsArticle
    from app.services.news import list_news

    now = datetime.now(UTC)
    session.add_all([
        NewsArticle(
            url_hash=f"{i + BASE_ID:064x}", url=f"https://example.com/news/{i}",
            title=f"News test {i}", source_domain="example.com",
            published_at=now + timedelta(minutes=i), fetched_at=now,
            expires_at=now + timedelta(hours=1), badge="EPL" if i < 4 else "UEFA",
        )
        for i in range(52)
    ])
    session.flush()
    first, cursor, total = list_news(session, now, badge=None, size=24, cursor=None)
    second, cursor, second_total = list_news(session, now, badge=None, size=24, cursor=cursor)
    assert total == second_total == len({a.id for a in first + second}) == 48
    assert cursor is None
    assert list_news(session, now, badge="EPL", size=24, cursor=None) == ([], None, 0)


def test_current_season_state_trusts_the_season_load_for_unjobbed_competitions(session):
    """A competition the hourly job never had to ask (no match in the period, e.g. a super
    cup months away) is not "unconfirmed" while its season load is fine (2026-11-19)."""
    from app.services.fixtures import sync_state

    now = datetime.now(UTC)
    row = session.get(CompetitionSeason, (547, 2026))
    if row is None or row.availability != "available":
        pytest.skip("Italian Super Cup 2026 not loaded")
    row.fixtures_synced_at = row.fixtures_failed_at = None
    row.season_fixtures_synced_at, row.season_fixtures_failed_at = now, None
    session.flush()
    assert 547 not in sync_state(session).failed_competition_ids
    row.season_fixtures_failed_at = now + timedelta(seconds=1)  # season load failed
    session.flush()
    assert 547 in sync_state(session).failed_competition_ids
    row.fixtures_synced_at, row.fixtures_failed_at = now, now + timedelta(seconds=2)
    session.flush()
    assert 547 in sync_state(session).failed_competition_ids  # a failed job run still counts


def test_failed_refresh_after_a_success_is_not_never_collected(session):
    """Both refreshes failing after earlier successes keeps the stored matches with the
    failure meta instead of "never collected" (Codex N1, 2026-11-19)."""
    from app.services.fixtures import sync_state

    later = datetime.now(UTC) + timedelta(hours=1)
    rows = list(session.scalars(
        select(CompetitionSeason).where(CompetitionSeason.availability == "available")
    ))
    if not any(r.fixtures_synced_at or r.season_fixtures_synced_at for r in rows):
        pytest.skip("nothing collected yet")
    for row in rows:
        row.fixtures_failed_at = row.season_fixtures_failed_at = later
    session.flush()
    start, end = schedule_period(session).bounds()
    state = sync_state(session, window=(start, end))
    assert not state.never_synced
    assert state.failed_competition_ids


def test_no_match_day_with_every_window_competition_failed_is_unavailable(session):
    """A day without stored matches whose every competition failed is "not collected" (503),
    even when a competition outside that day (e.g. a super cup months away) is fine
    (Codex 2차 N8, 2026-11-19)."""
    from app.api.errors import ApiError
    from app.api.routes.schedule import read_fixtures
    from app.services.fixtures import sync_state

    start, end = schedule_period(session).bounds()
    played = set(session.scalars(
        select(Fixture.kickoff_date_kst).where(Fixture.kickoff_date_kst.between(start, end))
    ))
    empty = next(
        (start + timedelta(days=n) for n in range((end - start).days + 1)
         if start + timedelta(days=n) not in played),
        None,
    )
    if empty is None:
        pytest.skip("every calendar day of the period has a stored match")
    rows = list(session.scalars(
        select(CompetitionSeason).where(CompetitionSeason.availability == "available")
    ))
    if not any(r.fixtures_synced_at or r.season_fixtures_synced_at for r in rows):
        pytest.skip("nothing collected yet")
    later = datetime.now(UTC) + timedelta(hours=1)
    state = sync_state(session, window=(empty, empty))
    relevant = set(state.relevant_competition_ids)
    assert relevant
    for row in rows:
        if row.competition_id in relevant:
            row.fixtures_failed_at = row.season_fixtures_failed_at = later
    session.flush()
    state = sync_state(session, window=(empty, empty))
    assert state.all_failed and not state.never_synced
    with pytest.raises(ApiError) as caught:
        read_fixtures(db=session, day=empty)
    assert caught.value.status_code == 503

    # One competition of that day confirmed again: an empty day with the failure meta.
    back = next(
        (r for r in rows if r.competition_id in relevant and r.season_fixtures_synced_at
         and r.fixtures_synced_at),
        None,
    )
    if back is None:
        return
    back.fixtures_failed_at = back.season_fixtures_failed_at = None
    session.flush()
    assert not sync_state(session, window=(empty, empty)).all_failed
    response = read_fixtures(db=session, day=empty)
    assert response.data == [] and response.meta.failed_competition_ids


@pytest.mark.parametrize("collected", [True, False])
def test_day_outside_every_season_is_empty_only_after_collection(session, collected):
    """No relevant season is a normal empty day, except before anything was collected (N11)."""
    from app.api.errors import ApiError
    from app.api.routes.schedule import read_fixtures
    from app.services.fixtures import sync_state

    start, end = schedule_period(session).bounds()
    played = set(session.scalars(
        select(Fixture.kickoff_date_kst).where(Fixture.kickoff_date_kst.between(start, end))
    ))
    empty = next(
        (start + timedelta(days=n) for n in range((end - start).days + 1)
         if start + timedelta(days=n) not in played),
        None,
    )
    if empty is None:
        pytest.skip("every calendar day of the period has a stored match")

    rows = list(session.scalars(select(CompetitionSeason)))
    for row in rows:
        row.start_date = start - timedelta(days=30)
        row.end_date = empty - timedelta(days=1)
        row.fixtures_synced_at = row.season_fixtures_synced_at = None
        row.fixtures_failed_at = row.season_fixtures_failed_at = None
    if collected:
        session.get(CompetitionSeason, (39, 2026)).season_fixtures_synced_at = datetime.now(UTC)
    session.flush()

    state = sync_state(session, window=(empty, empty))
    assert state.relevant_competition_ids == () and not state.all_failed
    assert state.never_synced is not collected
    if collected:
        response = read_fixtures(db=session, day=empty)
        assert response.data == [] and response.meta.failed_competition_ids == []
    else:
        with pytest.raises(ApiError) as caught:
            read_fixtures(db=session, day=empty)
        assert caught.value.status_code == 503


def test_live_sync_starts_at_kickoff_and_names_a_break(session):
    # Far ahead of real data: only this test's fixture counts.
    day = kst_today() + timedelta(days=400)
    kickoff = datetime(day.year, day.month, day.day, 3, 7, tzinfo=UTC)
    # Stored as if collected during the match (a live code is only live near its kickoff).
    now = kickoff + timedelta(hours=1)
    # Real matches live right now would keep the job on: out of scope (rolled back).
    session.execute(text("UPDATE fixtures SET status = 'finished' WHERE status = 'live'"))
    upsert_fixtures(session, [item(31, kickoff, "NS")], now)
    session.flush()
    # Not before kickoff: `/fixtures?live=` lists started matches only (2026-11-22).
    assert not needs_live_sync(session, kickoff - timedelta(minutes=30))
    assert not needs_live_sync(session, kickoff - timedelta(seconds=1))
    assert needs_live_sync(session, kickoff)
    assert needs_live_sync(session, kickoff + timedelta(hours=2, minutes=59))
    assert not needs_live_sync(session, kickoff + timedelta(hours=3, minutes=1))

    def shown(short, elapsed):
        upsert_fixtures(session, [item(31, kickoff, short, goals=(1, 0), elapsed=elapsed)], now)
        session.flush()
        match = next(m for m in fixtures_on(session, kickoff.date())[0] if m.id == BASE_ID + 31)
        return match.status, match.elapsed, match.live_break

    assert shown("1H", 30) == ("live", 30, None)
    assert shown("HT", 45) == ("live", 45, "half_time")
    assert shown("BT", 90) == ("live", 90, "extra_time")
    assert shown("2H", 50) == ("live", 50, None)
    assert shown("FT", 90) == ("finished", None, None)


def test_a_live_code_long_after_kickoff_is_not_in_play(session):
    """1570410 (2026-12-06): a match left "Match Interrupted" (INT) for two months kept the
    live job calling twice a minute and showed as live on its teams' pages."""
    day = kst_today() + timedelta(days=400)
    kickoff = datetime(day.year, day.month, day.day, 3, 7, tzinfo=UTC)
    session.execute(text("UPDATE fixtures SET status = 'finished' WHERE status = 'live'"))
    fid = BASE_ID + 32

    def status():
        session.flush()
        return session.scalar(text("SELECT status FROM fixtures WHERE id = :id"), {"id": fid})

    # Interrupted during the match: still in play (D-17), followed every minute.
    upsert_fixtures(session, [item(32, kickoff, "INT", goals=(0, 0))], kickoff + timedelta(hours=1))
    assert status() == "live"
    assert needs_live_sync(session, kickoff + timedelta(hours=5, minutes=59))
    # Past LIVE_MAX_AGE the stored row is no longer followed, even before a refresh rewrites it.
    later = kickoff + timedelta(hours=6, minutes=1)
    assert not needs_live_sync(session, later)
    assert BASE_ID + 32 not in live_targets(session, later)
    # A refresh then stores it as "확인 필요", out of the live-first lists.
    upsert_fixtures(session, [item(32, kickoff, "INT", goals=(0, 0))], later)
    assert status() == "unknown"
    _, upcoming, _ = next_for_teams(session, [CITY], later)
    assert fid not in {m.id for m in upcoming}
    # A pause the live list keeps showing stays "확인 필요" (it would loop again otherwise).
    store_fixture_records(session, [item(32, kickoff, "INT", goals=(0, 0))], later,
                          listed_live=True)
    assert status() == "unknown"
    # Listed as being played right now (resumed): in play whatever its kickoff, and followed
    # the next minutes while the list keeps confirming it (Codex N2).
    store_fixture_records(session, [item(32, kickoff, "2H", goals=(0, 0), elapsed=60)], later,
                          listed_live=True)
    assert status() == "live"
    assert fid in live_targets(session, later + timedelta(minutes=1))
    assert fid not in live_targets(session, later + timedelta(minutes=11))
    # Codex N6: an id or detail answer, or a short pause in the live list, right after that
    # confirmation keeps it live for the rest of the 10 minutes - without extending them.
    synced = text("SELECT synced_at FROM fixtures WHERE id = :id")
    half = later + timedelta(seconds=30)
    store_fixture_records(session, [item(32, kickoff, "2H", goals=(0, 0), elapsed=61)], half)
    assert status() == "live"
    assert session.scalar(synced, {"id": fid}) == later
    store_fixture_records(session, [item(32, kickoff, "INT", goals=(0, 0))],
                          later + timedelta(minutes=1), listed_live=True)
    assert status() == "live"
    assert fid in live_targets(session, later + timedelta(minutes=9))
    assert fid not in live_targets(session, later + timedelta(minutes=11))
    # Past the hold a read is no longer held: "확인 필요", and no longer followed.
    store_fixture_records(session, [item(32, kickoff, "2H", goals=(0, 0), elapsed=70)],
                          later + timedelta(minutes=11))
    assert status() == "unknown"
    assert fid not in live_targets(session, later + timedelta(minutes=11, seconds=1))
    # Codex N9: when one answer repeats the id, the last item (here the final whistle) decides,
    # not the hold an earlier pause item of the same id asked for.
    store_fixture_records(session, [item(32, kickoff, "2H", goals=(0, 0), elapsed=71)],
                          later + timedelta(minutes=12), listed_live=True)
    assert status() == "live"
    store_fixture_records(
        session,
        [item(32, kickoff, "INT", goals=(0, 0)), item(32, kickoff, "FT", goals=(1, 0))],
        later + timedelta(minutes=13),
    )
    assert status() == "finished"
    assert session.scalar(text("SELECT status_short_raw FROM fixtures WHERE id = :id"),
                          {"id": fid}) == "FT"

    # Codex N1: a live code for a kickoff still ahead is a broken answer, not a live match...
    upsert_fixtures(session, [item(32, kickoff, "1H", goals=(0, 0))], kickoff - timedelta(days=2))
    assert status() == "unknown"
    # ...and a live row already stored with a future kickoff is not followed until then.
    session.execute(text("UPDATE fixtures SET status = 'live' WHERE id = :id"), {"id": fid})
    assert not needs_live_sync(session, kickoff - timedelta(days=1))


def test_a_live_row_no_longer_followed_is_stored_as_unknown(session):
    """1570410 after deploy (2026-12-06): its hold ended with following, so no answer came to
    correct it and it stayed live. The live job's minute check stores such a row as
    "확인 필요" without an external request, whatever happened to the reads before."""
    from app.sync.fixtures import _live_precheck

    def row(fid):
        session.flush()
        return session.execute(
            text("SELECT status, status_short_raw, goals_home, synced_at FROM fixtures"
                 " WHERE id = :id"), {"id": BASE_ID + fid}
        ).one()

    now = datetime.now(UTC)
    old = now - timedelta(days=2)
    upsert_fixtures(session, [item(34, old, "INT", goals=(1, 0)),
                              item(35, old, "INT", goals=(1, 0))], old + timedelta(hours=1))
    upsert_fixtures(session, [item(36, now - timedelta(hours=1), "2H", goals=(0, 0))], now)
    gone, held = now - timedelta(minutes=85), now - timedelta(minutes=5)
    for fid, synced in ((34, gone), (35, held)):
        session.execute(text("UPDATE fixtures SET synced_at = :t WHERE id = :id"),
                        {"t": synced, "id": BASE_ID + fid})

    _live_precheck(session, {})
    # Out of following: "확인 필요", the provider code, score and last read kept.
    assert tuple(row(34)) == ("unknown", "INT", 1, gone)
    # Still held by a recent confirmation, and a match inside the in-play span: untouched.
    assert row(35).status == "live"
    assert row(36).status == "live"
    # The hold ends exactly where following ends.
    assert expire_unconfirmed_live(session, held + timedelta(minutes=10)) == 0
    assert row(35).status == "live"
    expire_unconfirmed_live(session, held + timedelta(minutes=10, microseconds=1))
    assert row(35).status == "unknown"


def test_a_live_confirmation_during_an_id_save_is_kept(session, monkeypatch):
    """Codex N8: the live list confirming a match while an id answer of it is being saved (the
    hold used to be read before the write) must not be overwritten with "확인 필요"."""
    from app.services import fixtures as fixture_service

    day = kst_today() + timedelta(days=400)
    kickoff = datetime(day.year, day.month, day.day, 3, 7, tzinfo=UTC)
    fid = BASE_ID + 33
    upsert_fixtures(session, [item(33, kickoff, "INT", goals=(0, 0))], kickoff + timedelta(hours=1))
    now = kickoff + timedelta(hours=7)
    confirmed = now - timedelta(seconds=5)
    save_teams = fixture_service.upsert_teams

    def confirm_then_save_teams(*args, **kwargs):
        # Stands for the live job committing its confirmation in the middle of this save.
        session.execute(
            text("UPDATE fixtures SET status = 'live', synced_at = :t WHERE id = :id"),
            {"t": confirmed, "id": fid},
        )
        return save_teams(*args, **kwargs)

    monkeypatch.setattr(fixture_service, "upsert_teams", confirm_then_save_teams)
    store_fixture_records(session, [item(33, kickoff, "2H", goals=(0, 0), elapsed=62)], now)
    row = session.execute(
        text("SELECT status, synced_at FROM fixtures WHERE id = :id"), {"id": fid}
    ).one()
    assert tuple(row) == ("live", confirmed)


# Every query now, whatever real refreshes the shared database recorded today.
FORCE = {"force": "true"}


def _brave_news(handler, monkeypatch):
    from app.config import settings
    from app.providers.brave_news import BraveNewsClient
    from app.sync import news as news_jobs

    monkeypatch.setattr(news_jobs, "_client", lambda: BraveNewsClient(
        SecretStr("test"), transport=httpx.MockTransport(handler), sleep=lambda _: None,
    ))
    alerts = []
    monkeypatch.setattr(news_jobs, "notify_news", lambda notice: alerts.append(notice.title))
    # Real refreshes recorded in the shared database must not stop the fake one.
    monkeypatch.setattr(settings, "news_daily_request_limit", 10_000)
    monkeypatch.setattr(settings, "news_monthly_budget_usd", 1_000.0)
    return news_jobs, alerts


def test_brave_news_is_classified_and_stored_without_description(session, monkeypatch):
    """Collection → classification → DB with fake Brave answers (2026-12-02): the
    description decides the badge in memory and is not stored."""
    from app.models.news import NewsArticle, NewsArticleTeam
    from app.services.news import list_news

    published = (datetime.now(UTC) - timedelta(hours=1)).replace(microsecond=0, tzinfo=None)

    def handler(request):
        query = request.url.params["q"]
        rows = [{
            # Korean headlines rarely name the competition: the description gives the badge.
            "title": f"홀란, 맨시티 홈 통산 100호골 폭발 990005-{abs(hash(query))}",
            "url": f"https://www.yna.co.kr/brave/haaland/{abs(hash(query))}",
            "description": "프리미어리그 맨시티 홀란이 홈 100호골을 넣었다",
            "page_age": published.isoformat(),
        }, {
            # A page about something else whose description names a team and a league
            # (site-wide text) is not football news (user decision 2026-12-03).
            "title": "2026년 낚시조끼 추천, 가성비 베스트 5 990002",
            "url": f"https://www.yna.co.kr/brave/fishing/{abs(hash(query))}",
            "description": "라리가 선두 바르셀로나 하피냐 18골",
            "page_age": published.isoformat(),
        }, {
            # A football story from a site off the source list (2026-12-03) is not stored.
            "title": f"맨시티 프리미어리그 승리 990006-{abs(hash(query))}",
            "url": f"https://blog.example.com/brave/{abs(hash(query))}",
            "description": "라리가 선두 바르셀로나 하피냐 18골",
            "page_age": published.isoformat(),
        }, {
            "title": f"맨시티, {query} 선두 경쟁에서 승리 990001 - 테스트일보",
            "url": f"https://www.yna.co.kr/brave/{abs(hash(query))}?utm_source=x",
            "description": "프리미어리그 선두 경쟁" if query == "프리미어리그" else "",
            "page_age": published.isoformat(),
            "thumbnail": {"src": "https://imgs.search.brave.com/x"},
        }]
        return httpx.Response(200, json={"type": "news", "results": rows})

    news_jobs, alerts = _brave_news(handler, monkeypatch)
    # Stored before the title rules (2026-12-03): cleaned or dropped by the next refresh.
    earlier = datetime.now(UTC) - timedelta(hours=2)
    old = [
        NewsArticle(
            url_hash=f"{990_003 + i:064x}", url=f"https://{host}/old/{i}",
            source_domain=host, title=title, published_at=earlier,
            fetched_at=earlier, expires_at=earlier + timedelta(hours=72),
            badge="UEFA" if i in (5, 6) else None if i == 7 else "LaLiga",
        )
        for i, (host, title) in enumerate([
            ("sports.khan.co.kr", "레알 마드리드, 라리가 선두 탈환 990003 : 라리가 : 테스트일보"),
            ("sports.khan.co.kr", "2026년 낚시조끼 추천, 가성비 베스트 5 990004"),
            ("blog.example.com", "레알 마드리드, 라리가 2연승 990007"),
            ("sports.khan.co.kr", "레알 마드리드 홈구장, 월드컵 결승 유치 990008"),
            ("sports.khan.co.kr", "레알 마드리드, 코파 델 레이 8강 진출 990011"),
            ("sports.khan.co.kr", "레알 마드리드, 새 디렉터 선임 990009"),
            ("sports.khan.co.kr", "[챔스] 레알 마드리드 원정 승리 990010"),
            # Stored without a badge by an older rule; the headline alone gives the league.
            ("sports.khan.co.kr", "레알 마드리드, 바르셀로나와 1-1 무승부 990012"),
        ])
    ]
    session.add_all(old)
    session.flush()
    # Linked by an older rule to a club named only in its description (Manchester City).
    session.add_all([
        NewsArticleTeam(article_id=old[0].id, team_id=50),
        NewsArticleTeam(article_id=old[3].id, team_id=541),
    ])
    session.flush()
    ctx = JobContext(session=session, params=FORCE)
    news_jobs.sync_news(ctx)
    assert ctx.api_requests == len(news_jobs.QUERIES) and alerts == []
    kept = session.get(NewsArticle, old[0].id)
    # The tail is cut; the stored badge stays (its description is not kept).
    assert kept.title == "레알 마드리드, 라리가 선두 탈환 990003" and kept.badge == "LaLiga"
    haaland = session.scalars(
        select(NewsArticle).where(NewsArticle.title.contains("100호골 폭발 990005"))
    ).all()
    assert haaland and {a.badge for a in haaland} == {"EPL"}
    assert session.get(NewsArticle, old[1].id) is None
    assert session.get(NewsArticle, old[2].id) is None
    # Team links follow the headline; a cup or FIFA tournament in the headline drops the
    # badge (team news only, user decision 2026-12-03).
    def linked(article_id):
        return set(session.scalars(
            select(NewsArticleTeam.team_id).where(NewsArticleTeam.article_id == article_id)
        ))
    assert linked(old[0].id) == {541}
    tournament = session.get(NewsArticle, old[3].id)
    assert tournament.badge is None and linked(tournament.id) == {541}
    assert session.get(NewsArticle, old[4].id).badge is None
    assert session.get(NewsArticle, old[7].id).badge == "LaLiga"
    # A stored UEFA badge stays only when the headline supports it.
    assert session.get(NewsArticle, old[5].id).badge is None
    assert session.get(NewsArticle, old[6].id).badge == "UEFA"
    title = "맨시티, 프리미어리그 선두 경쟁에서 승리 990001"
    stored = session.scalar(select(NewsArticle).where(NewsArticle.title == title))
    assert stored is not None and stored.badge == "EPL"
    assert stored.url.startswith("https://www.yna.co.kr/brave/")
    assert stored.source_domain == "yna.co.kr"
    assert not hasattr(stored, "description")
    # The site tail is cut from the stored title; the unrelated page is not stored.
    assert session.scalar(
        select(func.count()).select_from(NewsArticle).where(
            NewsArticle.title.contains("990002") | NewsArticle.title.contains("990006")
        )
    ) == 0
    items, _, _ = list_news(session, datetime.now(UTC), badge="EPL", size=48, cursor=None)
    shown = next(i for i in items if i.id == stored.id)
    assert "description" not in shown.model_dump()


def test_brave_news_stops_at_the_daily_limit_and_alerts_once(session, monkeypatch):
    from app.config import settings
    from app.models.sync_run import SyncRun

    calls = []

    def handler(request):
        calls.append(request.url.params["q"])
        return httpx.Response(200, json={"type": "news", "results": []})

    news_jobs, alerts = _brave_news(handler, monkeypatch)
    today = news_jobs.recorded_usage(session, datetime.now(UTC)).today
    monkeypatch.setattr(settings, "news_daily_request_limit", today + 3)
    ctx = JobContext(session=session, params=FORCE)
    with pytest.raises(JobPartialFailure) as caught:
        news_jobs.sync_news(ctx)
    assert len(calls) == 3 and ctx.api_requests == 3
    assert str(caught.value).startswith("Stopped: daily request limit")
    assert alerts == ["뉴스 수집 중지 · 하루 호출 상한"]
    # A later stopped refresh the same day sends no second alert.
    session.add(SyncRun(
        job="news", params={}, status="failed", api_requests=3, finished_at=datetime.now(UTC),
        error_summary=f"JobPartialFailure: {caught.value}",
    ))
    session.flush()
    with pytest.raises(JobPartialFailure):
        news_jobs.sync_news(JobContext(session=session, params=FORCE))
    assert len(alerts) == 1
    # The hourly check then skips without a row until the KST day ends (2026-12-03).
    monkeypatch.setattr(news_jobs, "due_queries", lambda *_: ["라리가"])
    assert not news_jobs._any_due(session, {})
    assert news_jobs._any_due(session, FORCE)
    monkeypatch.setattr(settings, "news_daily_request_limit", 10_000)
    assert news_jobs._any_due(session, {})


def test_brave_news_alerts_on_the_third_failure_in_a_row(session, monkeypatch):
    from app.config import settings
    from app.models.sync_run import SyncRun

    news_jobs, alerts = _brave_news(lambda _: httpx.Response(500, json={}), monkeypatch)
    # Only the failure streak is under test here, not the request limits.
    monkeypatch.setattr(settings, "news_daily_request_limit", 10_000)
    monkeypatch.setattr(settings, "news_monthly_budget_usd", 1_000.0)
    later = datetime.now(UTC) + timedelta(days=1)  # newer than every stored run
    for minutes in (1, 2):
        session.add(SyncRun(job="news", params={}, status="failed", api_requests=8,
                            started_at=later + timedelta(minutes=minutes), finished_at=later,
                            error_summary="JobPartialFailure: Failed queries: 8 of 8"))
    session.flush()
    with pytest.raises(JobPartialFailure):
        news_jobs.sync_news(JobContext(session=session, params=FORCE))
    assert alerts == ["뉴스 수집 연속 실패"]
    # A fourth failure in a row does not alert again.
    session.add(SyncRun(job="news", params={}, status="failed", api_requests=8,
                        started_at=later + timedelta(minutes=3), finished_at=later,
                        error_summary="JobPartialFailure: Failed queries: 8 of 8"))
    session.flush()
    with pytest.raises(JobPartialFailure):
        news_jobs.sync_news(JobContext(session=session, params=FORCE))
    assert alerts == ["뉴스 수집 연속 실패"]


def test_brave_news_retries_a_transient_failure_once(session, monkeypatch):
    """Timeout / connection / 5xx: one more try in the same run, counted; a second failure
    waits for the next slot (2026-12-03)."""
    calls = []

    def handler(request):
        query = request.url.params["q"]
        calls.append(query)
        if query == "라리가" and calls.count(query) == 1:
            return httpx.Response(503, text="busy")
        if query == "리그앙":
            raise httpx.ConnectTimeout("slow")
        return httpx.Response(200, json={"type": "news", "results": []})

    news_jobs, alerts = _brave_news(handler, monkeypatch)
    ctx = JobContext(session=session, params=FORCE)
    with pytest.raises(JobPartialFailure) as caught:
        news_jobs.sync_news(ctx)
    assert calls.count("라리가") == 2 and calls.count("리그앙") == 2
    assert ctx.api_requests == len(news_jobs.QUERIES) + 2
    assert str(caught.value) == "Failed queries: 1 of 8"
    # Both count as sent: the failed query is not asked again before its next slot.
    sent = [query for query, _ in ctx.recorded["requests"]]
    assert sorted(sent) == sorted([*news_jobs.QUERIES, "라리가", "리그앙"])


def test_brave_news_refusals_and_limits_are_not_retried(session, monkeypatch):
    calls = []

    def handler(request):
        calls.append(request.url.params["q"])
        if request.url.params["q"] == "세리에A":
            return httpx.Response(429, json={"error": {"code": "RATE_LIMITED"}})
        return httpx.Response(200, json={"type": "news", "results": []})

    news_jobs, _ = _brave_news(handler, monkeypatch)
    ctx = JobContext(session=session, params=FORCE)
    with pytest.raises(JobPartialFailure):
        news_jobs.sync_news(ctx)
    assert calls == ["프리미어리그", "라리가", "세리에A"]
    assert [query for query, _ in ctx.recorded["requests"]] == calls


def test_news_queries_are_due_by_their_competitions_matchday_in_kst(session, monkeypatch):
    """Matchday every 4 hours, otherwise every 8, from 00:00 KST (2026-12-03). A far
    future day keeps the shared database's real fixtures and runs out of the way."""
    from app.config import settings
    from app.core.kst import KST
    from app.models.sync_run import SyncRun
    from app.sync import news as news_jobs

    monkeypatch.setattr(settings, "news_matchday_interval_hours", 4)
    monkeypatch.setattr(settings, "news_offday_interval_hours", 8)
    day = date(2031, 7, 15)
    evening = datetime(2031, 7, 14, 19, 30, tzinfo=UTC)  # 04:30 KST on the 15th
    upsert_fixtures(session, [
        item(41, evening, "NS"),
        # A called-off match does not make a matchday.
        item(42, evening, "Canc", league=61),
    ], datetime.now(UTC))
    session.flush()
    assert news_jobs.matchday_competitions(session, day) == {39}

    def at(hour, minute=0):
        return datetime(2031, 7, 15, hour, minute, tzinfo=KST)

    assert news_jobs.due_queries(session, at(0, 10)) == list(news_jobs.QUERIES)
    def sent(*queries, minute=0, second=30):
        stamp = at(0, minute) + timedelta(seconds=second)
        return [[query, stamp.isoformat()] for query in queries]

    session.add(SyncRun(
        job="news", params={"requests": sent(*news_jobs.QUERIES)}, status="succeeded",
        api_requests=8, started_at=at(0, 0) + timedelta(seconds=30), finished_at=at(0, 1),
    ))
    session.flush()
    assert news_jobs.due_queries(session, at(3, 59)) == []
    assert news_jobs.due_queries(session, at(5, 10)) == ["프리미어리그"]
    later = at(5, 10) + timedelta(seconds=5)
    session.add(SyncRun(
        job="news", params={"requests": [["프리미어리그", later.isoformat()]] * 2},
        status="failed", api_requests=2, started_at=later, finished_at=at(5, 11),
    ))
    session.flush()
    # Even a failed request waits for the next slot; after downtime each query gets one
    # request for its latest slot (16:00), not one per missed slot.
    assert news_jobs.due_queries(session, at(7, 59)) == []
    assert news_jobs.due_queries(session, at(17, 30)) == list(news_jobs.QUERIES)
    assert news_jobs._any_due(session, FORCE)


def test_news_requests_count_at_their_own_time(session, monkeypatch):
    """Codex 2026-12-03: a run that starts just before midnight KST (or a UTC month's end)
    counts its later requests in the new day / month, and a query requested after a slot
    boundary is not due again for that slot."""
    from app.config import settings
    from app.core.kst import KST
    from app.models.sync_run import SyncRun
    from app.sync import news as news_jobs

    monkeypatch.setattr(settings, "news_matchday_interval_hours", 4)
    monkeypatch.setattr(settings, "news_offday_interval_hours", 4)
    # 2031-08-01 00:00 KST; the UTC month starts 9 hours later.
    midnight = datetime(2031, 8, 1, 0, 0, tzinfo=KST)
    start = midnight - timedelta(seconds=1)
    after = midnight + timedelta(seconds=5)
    session.add(SyncRun(
        job="news", status="succeeded", api_requests=8, started_at=start,
        finished_at=after,
        params={"requests": [[q, after.isoformat()] for q in news_jobs.QUERIES]},
    ))
    session.flush()
    usage = news_jobs.recorded_usage(session, midnight + timedelta(minutes=10))
    # Started on July 31 (KST), sent on August 1: today counts them (UTC is still July).
    assert usage.today == 8 and usage.month == 8
    assert news_jobs.due_queries(session, midnight + timedelta(minutes=10)) == []
    month = datetime(2031, 8, 1, 0, 0, tzinfo=UTC)
    session.add(SyncRun(
        job="news", status="succeeded", api_requests=2, started_at=month - timedelta(seconds=1),
        finished_at=month, params={"requests": [
            ["라리가", (month + timedelta(seconds=3)).isoformat()],
            ["라리가", (month - timedelta(seconds=1)).isoformat()],
        ]},
    ))
    session.flush()
    usage = news_jobs.recorded_usage(session, month + timedelta(minutes=1))
    assert usage.month == 1 and usage.today == 10
    # The running job's own requests count too, by their time.
    own = [month + timedelta(seconds=10)] * 3
    assert news_jobs.recorded_usage(session, month + timedelta(minutes=1), own).month == 4


@pytest.mark.parametrize(
    "boundary",
    [
        datetime(2031, 9, 1, tzinfo=UTC),
        datetime(2031, 8, 31, 15, tzinfo=UTC),
        datetime(2031, 8, 31, 19, tzinfo=UTC),
    ],
    ids=["utc-month", "kst-day", "slot"],
)
def test_requests_are_timed_after_the_interval_wait(session, monkeypatch, boundary):
    """Codex 2026-12-03: a request sent after the client's interval wait crosses into a new
    month is recorded (and limited) at its send time, not at the time before the wait."""
    from app.providers import brave_news

    clock = [boundary - timedelta(seconds=1.5)]
    monotonic = [0.0]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    def advance(seconds):
        clock[0] += timedelta(seconds=seconds)
        monotonic[0] += seconds

    actual = []

    def respond(request):
        actual.append([request.url.params["q"], clock[0].isoformat()])
        return httpx.Response(200, json={"results": []})

    news_jobs, _ = _brave_news(respond, monkeypatch)
    recorded_usage = news_jobs.recorded_usage

    def delayed_usage(db, at, own=()):
        result = recorded_usage(db, at, own)
        advance(0.3)
        return result

    monkeypatch.setattr(brave_news.time, "monotonic", lambda: monotonic[0])
    monkeypatch.setattr(news_jobs, "datetime", Clock)
    monkeypatch.setattr(news_jobs, "recorded_usage", delayed_usage)
    monkeypatch.setattr(news_jobs, "QUERIES", ("프리미어리그", "라리가"))
    monkeypatch.setattr(news_jobs, "_client", lambda: brave_news.BraveNewsClient(
        SecretStr("test"), transport=httpx.MockTransport(respond), sleep=advance,
    ))
    ctx = JobContext(session=session, params=FORCE)
    news_jobs.sync_news(ctx)
    assert ctx.recorded["requests"] == actual
    assert ctx.api_requests == len(actual) == 2
    assert datetime.fromisoformat(actual[0][1]) < boundary
    assert datetime.fromisoformat(actual[1][1]) >= boundary
    own = [datetime.fromisoformat(at) for _, at in actual]
    usage = recorded_usage(session, clock[0], own)
    assert usage.today == sum(at >= news_jobs.kst_midnight(clock[0]) for at in own)
    assert usage.month == sum(at >= news_jobs._month_start(clock[0]) for at in own)


def test_stop_alerts_count_by_the_time_of_the_stop(session):
    """Codex 2026-12-03: a run started before midnight (KST) and stopped after it is that
    new day's stop, so the day gets one alert only."""
    from app.core.kst import KST
    from app.models.sync_run import SyncRun
    from app.sync import news as news_jobs

    midnight = datetime(2031, 10, 1, 0, 0, tzinfo=KST)
    session.add(SyncRun(
        job="news", status="failed", api_requests=3, started_at=midnight - timedelta(seconds=2),
        finished_at=midnight + timedelta(seconds=5),
        params={"stopped_at": (midnight + timedelta(seconds=3)).isoformat()},
        error_summary="JobPartialFailure: Stopped: daily request limit 48 (48 used today, KST)",
    ))
    session.flush()
    assert news_jobs._stopped_already(session, "daily", midnight + timedelta(hours=1))
    assert not news_jobs._stopped_already(session, "daily", midnight + timedelta(days=1))


def test_an_unfit_copy_does_not_take_the_title_of_a_fit_one(session, monkeypatch):
    """Codex 2026-12-03: of two stored copies of one headline, the off-list one (lower id) is
    dropped and the listed one stays."""
    from app.models.news import NewsArticle
    from app.sync import news as news_jobs

    earlier = datetime.now(UTC) - timedelta(hours=2)
    copies = [
        NewsArticle(
            url_hash=f"{990_050 + i:064x}", url=f"https://{host}/copy/{i}", source_domain=host,
            title="맨시티, 프리미어리그 선두 탈환 990050 - 연합뉴스", published_at=earlier,
            fetched_at=earlier, expires_at=earlier + timedelta(hours=72), badge="EPL",
        )
        for i, host in enumerate(["blog.example.com", "yna.co.kr"])
    ]
    session.add_all(copies)
    session.flush()
    index, participation = news_jobs._alias_index(session), news_jobs._participation(session)
    news_jobs.reapply_rules(session, index, participation, datetime.now(UTC))
    session.flush()
    assert session.get(NewsArticle, copies[0].id) is None
    assert session.get(NewsArticle, copies[1].id) is not None


def test_retitled_duplicates_are_dropped(session, monkeypatch):
    """Codex 2026-12-03: a stored title with a site tail and a new copy of the same headline
    under another URL end up as one article."""
    from app.models.news import NewsArticle

    published = (datetime.now(UTC) - timedelta(hours=1)).replace(microsecond=0, tzinfo=None)

    def handler(request):
        rows = [{
            "title": "맨시티, 프리미어리그 선두 탈환 990030",
            "url": f"https://www.yna.co.kr/dup/new/{abs(hash(request.url.params['q']))}",
            "description": "프리미어리그 선두", "page_age": published.isoformat(),
        }]
        return httpx.Response(200, json={"type": "news", "results": rows})

    news_jobs, _ = _brave_news(handler, monkeypatch)
    earlier = datetime.now(UTC) - timedelta(hours=2)
    old = [
        NewsArticle(
            url_hash=f"{990_030 + i:064x}", url=f"https://www.yna.co.kr/dup/old/{i}",
            source_domain="yna.co.kr", title=title, published_at=earlier, fetched_at=earlier,
            expires_at=earlier + timedelta(hours=72), badge="EPL",
        )
        for i, title in enumerate([
            "맨시티, 프리미어리그 선두 탈환 990030 - 연합뉴스",
            "맨시티, 프리미어리그 선두 탈환 990030 | 연합뉴스",
        ])
    ]
    session.add_all(old)
    session.flush()
    news_jobs.sync_news(JobContext(session=session, params=FORCE))
    copies = session.scalars(
        select(NewsArticle).where(NewsArticle.title.contains("선두 탈환 990030"))
    ).all()
    assert [(a.id, a.title) for a in copies] == [
        (old[0].id, "맨시티, 프리미어리그 선두 탈환 990030"),
    ]


def test_expired_news_is_removed_apart_from_collection(session):
    """Codex 2026-12-03: the 72-hour limit holds while a request limit stops collection."""
    from app.models.news import NewsArticle
    from app.sync import news as news_jobs

    past = datetime.now(UTC) - timedelta(hours=80)
    gone = NewsArticle(
        url_hash=f"{990_040:064x}", url="https://www.yna.co.kr/expired", source_domain="yna.co.kr",
        title="만료 기사 990040", published_at=past, fetched_at=past,
        expires_at=past + timedelta(hours=72), badge="EPL",
    )
    session.add(gone)
    session.flush()
    assert news_jobs._any_expired(session, {})
    news_jobs.expire_news(JobContext(session=session, params={}))
    assert session.get(NewsArticle, gone.id) is None
    assert not news_jobs._any_expired(session, {})


def test_news_purge_deletes_every_article_only_after_the_phrase(session):
    """Brave terms 13(c): a manual purge with a typed confirmation (rolled back here)."""
    from contextlib import nullcontext

    from app import news_purge
    from app.models.news import NewsArticle, NewsArticleTeam

    now = datetime.now(UTC)
    article = NewsArticle(
        url_hash=f"{990_020:064x}", url="https://www.yna.co.kr/purge", source_domain="yna.co.kr",
        title="레알 마드리드, 라리가 선두 990020", published_at=now, fetched_at=now,
        expires_at=now + timedelta(hours=72), badge="LaLiga",
    )
    session.add(article)
    session.flush()
    session.add(NewsArticleTeam(article_id=article.id, team_id=MADRID))
    session.flush()

    def run(answer):
        return news_purge.main(
            [], session_factory=lambda: nullcontext(session), ask=lambda _: answer
        )

    assert run("yes") == 2 and session.get(NewsArticle, article.id) is not None
    assert run("delete all news") == 0
    assert news_purge.news_counts(session) == (0, 0)


def test_prematch_lineups_checks_five_times_and_keeps_a_stored_lineup(session):
    """04 8: checks 40/30/20/10/0 min before kickoff for scheduled matches only; an empty
    answer never wipes a stored lineup; a failed check shows as a failure before kickoff."""
    from app.models.match_detail import FixtureDetail
    from app.services.match_detail import (
        mark_record_failures,
        prematch_lineup_targets,
        read_records,
        store_prematch_lineups,
    )

    day = kst_today() + timedelta(days=401)
    kickoff = datetime(day.year, day.month, day.day, 12, 30, tzinfo=UTC)
    now0 = datetime.now(UTC)
    upsert_fixtures(session, [
        item(41, kickoff, "NS"),
        item(42, kickoff, "PST"),  # postponed: never checked
        item(43, kickoff + timedelta(minutes=5), "NS"),
    ], now0)
    session.flush()
    mine = {BASE_ID + 41, BASE_ID + 43}

    def due(at):
        return set(prematch_lineup_targets(session, at)) & (mine | {BASE_ID + 42})

    runs = [kickoff - timedelta(minutes=m) for m in range(50, -10, -5)]
    checked = [r for r in runs if BASE_ID + 41 in due(r)]
    assert [int((kickoff - r).total_seconds() // 60) for r in checked] == [40, 30, 20, 10, 0]
    assert all(BASE_ID + 42 not in due(r) for r in runs)
    # 12:30 and 12:35 kickoffs are checked in different runs (never twice in one).
    assert BASE_ID + 43 not in due(kickoff - timedelta(minutes=40))

    lineup = [{"team": {"id": CITY}, "formation": "4-3-3", "startXI": [], "substitutes": []}]
    answer = item(41, kickoff, "NS")
    at = kickoff - timedelta(minutes=40)
    seen, stored = store_prematch_lineups(session, [{**answer, "lineups": []}], at)
    assert seen == {BASE_ID + 41} and stored == set()
    assert session.get(FixtureDetail, BASE_ID + 41) is None  # nothing out yet: no row
    fixture = session.get(Fixture, BASE_ID + 41)
    assert read_records(session, fixture)[0].lineups.status == "not_yet"
    # A failed check before anything is stored reads as a failure (Figma 838:19030).
    mark_record_failures(session, [BASE_ID + 41], at, prematch=True)
    session.flush()
    assert read_records(session, fixture)[0].lineups.status == "unavailable"
    # Published at -30: stored; an empty answer at -20 keeps it.
    before = lambda minutes: kickoff - timedelta(minutes=minutes)  # noqa: E731
    store_prematch_lineups(session, [{**answer, "lineups": lineup}], before(30))
    store_prematch_lineups(session, [{**answer, "lineups": []}], before(20))
    session.flush()
    row = session.get(FixtureDetail, BASE_ID + 41)
    assert row.lineups == lineup and row.fetched_status == "scheduled"
    assert row.last_failed_at is None
    # A match that has started meanwhile is left to the live path.
    _, stored = store_prematch_lineups(
        session, [{**item(41, kickoff, "1H", elapsed=1), "lineups": lineup + lineup}], kickoff
    )
    assert stored == set()


@pytest.mark.parametrize("short", ["1H", "FT"])
def test_late_prematch_answer_cannot_undo_a_status_transition(session, monkeypatch, short):
    from app.services import fixtures
    from app.services.match_detail import store_prematch_lineups

    kickoff = datetime.now(UTC)
    original = item(70, kickoff, "NS")
    lineup = [{"team": {"id": CITY}, "startXI": [
        {"player": {"id": 123, "name": "Keeper", "number": 1, "pos": "G"}},
    ]}]
    upsert_fixtures(session, [original], kickoff - timedelta(minutes=10))
    session.flush()
    upsert_teams = fixtures.upsert_teams
    injected = False

    def transition_before_fixture_write(db, teams, now):
        nonlocal injected
        upsert_teams(db, teams, now)
        if not injected:
            injected = True
            store_fixture_records(db, [{**item(70, kickoff, short, goals=(1, 0)),
                                       "lineups": lineup, "players": [], "statistics": []}], now)

    monkeypatch.setattr(fixtures, "upsert_teams", transition_before_fixture_write)
    seen, saved = store_prematch_lineups(
        session, [{**original, "lineups": lineup}], kickoff + timedelta(seconds=1),
    )
    session.flush()
    session.expire_all()
    match = session.get(Fixture, BASE_ID + 70)
    row = session.get(FixtureDetail, match.id)
    assert injected and seen == {match.id} and saved == set()
    assert match.status == ("live" if short == "1H" else "finished")
    assert row.fetched_status == match.status and row.lineups == lineup
    # Even a failed response from the old pre-match request cannot touch this row.
    from app.services.match_detail import mark_record_failures
    mark_record_failures(session, [match.id], kickoff + timedelta(seconds=2), prematch=True)
    assert row.last_failed_at is None


def test_prematch_failure_and_success_do_not_delay_first_live_records(session):
    from app.services.match_detail import (
        mark_record_failures,
        read_records,
        store_prematch_lineups,
    )

    kickoff = datetime.now(UTC)
    lineup = [{"team": {"id": CITY}, "startXI": [
        {"player": {"id": 123, "name": "Keeper", "number": 1, "pos": "G"}},
    ]}]
    for fid, succeeds in [(71, False), (72, True)]:
        answer = item(fid, kickoff, "NS")
        upsert_fixtures(session, [answer], kickoff)
        session.flush()
        if succeeds:
            store_prematch_lineups(session, [{**answer, "lineups": lineup}], kickoff)
        else:
            mark_record_failures(session, [BASE_ID + fid], kickoff, prematch=True)
        session.flush()
        upsert_fixtures(session, [item(fid, kickoff, "1H")], kickoff + timedelta(seconds=1))
        session.flush()
        session.expire_all()
        match = session.get(Fixture, BASE_ID + fid)
        row = session.get(FixtureDetail, match.id)
        at = kickoff + timedelta(seconds=1)
        assert detail_fetch_due(match, row, at)
        # A real full-record failure still starts its own five-minute cooldown.
        mark_record_failures(session, [match.id], at)
        session.flush()
        blocks, _ = read_records(session, match)
        assert blocks.statistics.status == "unavailable"
        assert blocks.events.status == "unavailable"
        if succeeds:
            assert blocks.lineups.status == "available"
        assert not detail_fetch_due(match, row, at + timedelta(seconds=299))
        assert detail_fetch_due(match, row, at + timedelta(seconds=301))


def test_prematch_empty_success_clears_failure_and_keeps_the_lineup(session):
    from app.services.match_detail import (
        mark_record_failures,
        read_records,
        store_prematch_lineups,
    )

    kickoff = datetime.now(UTC) + timedelta(minutes=40)
    answer = item(73, kickoff, "NS")
    upsert_fixtures(session, [answer], kickoff - timedelta(minutes=40))
    session.flush()
    match = session.get(Fixture, BASE_ID + 73)
    mark_record_failures(session, [match.id], kickoff - timedelta(minutes=40), prematch=True)
    session.flush()
    assert read_records(session, match)[0].lineups.status == "unavailable"
    store_prematch_lineups(session, [{**answer, "lineups": []}], kickoff - timedelta(minutes=30))
    session.flush()
    assert read_records(session, match)[0].lineups.status == "not_yet"
    lineup = [{"team": {"id": CITY}, "startXI": [
        {"player": {"id": 123, "name": "Keeper", "number": 1, "pos": "G"}},
    ]}]
    store_prematch_lineups(
        session, [{**answer, "lineups": lineup}], kickoff - timedelta(minutes=20),
    )
    session.flush()
    mark_record_failures(session, [match.id], kickoff - timedelta(minutes=10), prematch=True)
    session.flush()
    block = read_records(session, match)[0].lineups
    assert block.status == "available" and block.data and block.refresh_failed
    store_prematch_lineups(session, [{**answer, "lineups": []}], kickoff)
    session.flush()
    block = read_records(session, match)[0].lineups
    assert block.status == "available" and block.data and not block.refresh_failed


def test_prematch_requires_an_active_available_competition_and_confirmed_time(session):
    from app.models.reference import Competition
    from app.services.match_detail import prematch_lineup_targets

    kickoff = datetime.now(UTC) + timedelta(minutes=40)
    now = kickoff - timedelta(minutes=40)
    upsert_fixtures(session, [item(74, kickoff, "NS"), item(75, kickoff, "TBD")], now)
    session.flush()
    assert BASE_ID + 74 in prematch_lineup_targets(session, now)
    assert BASE_ID + 75 not in prematch_lineup_targets(session, now)
    competition = session.get(Competition, 39)
    competition.active = False
    session.flush()
    assert BASE_ID + 74 not in prematch_lineup_targets(session, now)
    competition.active = True
    season = session.get(CompetitionSeason, (39, 2026))
    season.availability = "no_data"
    session.flush()
    assert BASE_ID + 74 not in prematch_lineup_targets(session, now)


def test_kickoff_overlap_is_bounded_not_claimed_as_cross_job_deduplication(session):
    from app.services.match_detail import prematch_lineup_targets

    kickoff = datetime.now(UTC).replace(second=0, microsecond=0)
    upsert_fixtures(session, [item(76, kickoff, "NS")], kickoff)
    session.flush()
    assert BASE_ID + 76 in prematch_lineup_targets(session, kickoff)
    assert BASE_ID + 76 in live_targets(session, kickoff)
    # The final pre-match slot ends after 2.5 minutes; it never becomes a new poll loop.
    assert BASE_ID + 76 not in prematch_lineup_targets(
        session, kickoff + timedelta(minutes=2, seconds=30, microseconds=1),
    )


def test_named_finished_matches_are_read_again_by_hand_outside_the_window(session, monkeypatch):
    finished = session.scalar(select(Fixture.id).where(
        Fixture.status == "finished",
        Fixture.kickoff_at < datetime.now(UTC) - timedelta(days=30)).limit(1))
    scheduled = session.scalar(select(Fixture.id).where(Fixture.status == "scheduled").limit(1))
    if finished is None or scheduled is None:
        pytest.skip("needs an old finished and a scheduled match")
    params = {"fixtures": f"{finished},{scheduled}"}
    assert fixture_jobs._final_records_precheck(session, params)
    asked = []
    monkeypatch.setattr(fixture_jobs, "store_fixture_records",
                        lambda _s, items, _now: {i["fixture"]["id"] for i in items})

    class Client:
        def get(self, path, query):
            asked.append(query["ids"])
            return type("R", (), {"response": [{"fixture": {"id": finished}}]})()

    monkeypatch.setattr(JobContext, "api_football", lambda *args: Client())
    fixture_jobs.sync_final_records(JobContext(session=session, params=params))
    assert asked == [str(finished)]  # the scheduled match is not read
    with pytest.raises(ValueError):
        fixture_jobs.sync_final_records(JobContext(session=session, params={"fixtures": "0"}))
