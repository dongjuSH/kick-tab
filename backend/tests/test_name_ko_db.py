"""Korean names, step 1, against the dev database (chat 01, ⑥; opt-in, always rolled back).

Run: KICKTAB_DB_TESTS=1 uv run python -m pytest tests/test_name_ko_db.py
"""

import os
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import insert, text
from sqlalchemy.orm import Session

from app.models.standings import Player
from app.providers.api_football import ApiFootballClient
from app.providers.api_quota import MemoryQuota
from app.services.name_ko import NAMES_FROM, ProfileTarget, profile_targets, save_profile
from app.sync import name_ko as job
from app.sync.registry import JobContext, JobPartialFailure

pytestmark = pytest.mark.skipif(
    os.environ.get("KICKTAB_DB_TESTS") != "1",
    reason="opt-in: set KICKTAB_DB_TESTS=1 to run against the dev database (rolled back)",
)

NEW = 990_000_101
NOW = datetime(2026, 12, 10, 12, tzinfo=UTC)


@pytest.fixture
def session():
    from app.db.session import get_engine

    with get_engine().connect() as connection:
        transaction = connection.begin()
        try:
            made = Session(bind=connection, join_transaction_mode="create_savepoint")
            _set_real_jobs_aside(made)
            yield made
        finally:
            transaction.rollback()


def test_a_new_player_is_added_from_the_profile_or_the_lineup_name(session):
    profile = {"name": "A. Jashari", "firstname": "Ardon", "lastname": "Jashari",
               "birth_date": date(2002, 7, 30), "nationality": None, "photo_url": None}
    assert save_profile(session, ProfileTarget(NEW, 2, "A. Jashari", False), profile, NOW)
    assert save_profile(session, ProfileTarget(NEW + 1, 3, "B. Lineup", False), None, NOW)
    assert not save_profile(session, ProfileTarget(NEW + 2, 3, None, False), None, NOW)
    session.flush()
    first = session.get(Player, NEW)
    assert (first.firstname, first.birth_date) == ("Ardon", date(2002, 7, 30))
    assert first.profile_checked_at == NOW
    assert session.get(Player, NEW + 1).name == "B. Lineup"
    assert session.get(Player, NEW + 2) is None


def test_a_stored_value_is_never_replaced(session):
    session.execute(insert(Player).values(
        id=NEW, name="X", firstname="Kept", nationality="England", updated_at=NOW))
    profile = {"name": "X", "firstname": "Other", "lastname": "Last",
               "birth_date": date(2000, 1, 1), "nationality": "Spain", "photo_url": None}
    save_profile(session, ProfileTarget(NEW, 1, None, True), profile, NOW)
    session.flush()
    player = session.get(Player, NEW)
    assert (player.firstname, player.nationality) == ("Kept", "England")
    assert (player.lastname, player.birth_date) == ("Last", date(2000, 1, 1))


def test_read_players_are_not_asked_again_unless_rechecked(session):
    targets = profile_targets(session, (1,), recheck=True)
    assert targets, "squad players without a full name expected on the dev database"
    first = targets[0].player_id
    player = session.get(Player, first)
    player.profile_checked_at = None
    session.flush()
    assert first in {t.player_id for t in profile_targets(session, (1,))}
    player.profile_checked_at = NAMES_FROM
    session.flush()
    assert first not in {t.player_id for t in profile_targets(session, (1,))}
    assert first in {t.player_id for t in profile_targets(session, (1,), recheck=True)}


def test_the_job_stores_answers_and_reports_refused_ones(session, monkeypatch):
    first, second = (t.player_id for t in profile_targets(session, (1,), recheck=True)[:2])

    def handler(request: httpx.Request) -> httpx.Response:
        asked = int(request.url.params["player"])
        if asked == second:  # another player's answer: refused, asked again next run
            return httpx.Response(200, json={"errors": [], "response": [
                {"player": {"id": 1, "name": "Other"}}]})
        return httpx.Response(200, json={"errors": [], "response": [{"player": {
            "id": asked, "name": "P", "firstname": "Full", "lastname": "Name",
            "birth": {"date": "2001-02-03"}}}]})

    def fake_client(self, **_):
        api = ApiFootballClient(SecretStr("test"), transport=httpx.MockTransport(handler),
                                quota=MemoryQuota(1000))
        self._clients.append(api)
        return api

    monkeypatch.setattr(JobContext, "api_football", fake_client)
    ctx = JobContext(session=session, params={"tier": "1", "limit": "2", "recheck": "1"})
    with pytest.raises(JobPartialFailure, match=str(second)):
        job.sync_player_profiles(ctx)
    session.expire_all()
    assert session.get(Player, first).firstname == "Full"
    assert session.get(Player, second).firstname is None  # refused: nothing stored
    assert ctx.recorded == {"targets": 2, "saved": 1}


def test_the_unknown_player_id_zero_is_never_asked(session):
    assert all(t.player_id > 0 for t in profile_targets(session))


def test_wikidata_names_respect_the_operator_and_replace_ai(session):
    from app.models.name_ko import PlayerName
    from app.services.name_ko import save_wikidata_name

    session.execute(insert(Player).values(
        [{"id": NEW + i, "name": f"P{i}", "updated_at": NOW} for i in range(3)]))
    session.execute(insert(PlayerName).values([
        {"player_id": NEW, "name_en": "P0", "name_ko": "운영자", "source": "operator",
         "status": "confirmed", "locked": True},
        {"player_id": NEW + 1, "name_en": "P1", "name_ko": "에이아이", "source": "ai",
         "status": "generated", "locked": False, "ai_round": 1},
    ]))
    assert not save_wikidata_name(session, NEW, "P0", "Q1", "위키", NOW)
    assert save_wikidata_name(session, NEW + 1, "P1", "Q2", "위키", NOW)
    assert not save_wikidata_name(session, NEW + 2, "Raphinha", "Q3", "하파에우 지아스 벨롤리", NOW)
    session.expire_all()
    assert session.get(PlayerName, NEW).name_ko == "운영자"
    replaced = session.get(PlayerName, NEW + 1)
    assert (replaced.source, replaced.name_ko, replaced.ai_round) == ("wikidata", "위키", None)
    assert session.get(PlayerName, NEW + 2) is None


def test_the_wikidata_job_matches_by_birth_date_and_saves_labels(session, monkeypatch):
    from app.models.name_ko import PlayerName
    from app.services import player_photos as photos

    session.execute(insert(Player).values(
        id=NEW, name="A. Jashari", firstname="Ardon", lastname="Jashari",
        birth_date=date(2002, 7, 30), updated_at=NOW))
    monkeypatch.setattr(job, "SPARQL_INTERVAL", 0)
    monkeypatch.setattr(job, "MATCH_INTERVAL", 0)
    monkeypatch.setattr(job, "wikidata_targets", lambda s, only=None: ({}, [
        photos_target(NEW)]))

    class FakeWikimedia:
        requests = 0

        def candidates(self, dates):
            self.requests += 1
            return {date(2002, 7, 30): {"Q9": photos.Candidate("Q9", {"Ardon Jashari"})}}

        def item_names(self, qids):
            self.requests += 1
            return {"Q9": photos.ItemNames(label="아르돈 야샤리")}

    ctx = JobContext(session=session, params={})
    job.sync_player_names_wikidata(ctx, FakeWikimedia())
    session.expire_all()
    row = session.get(PlayerName, NEW)
    assert (row.name_ko, row.wikidata_qid, row.source, row.status) == (
        "아르돈 야샤리", "Q9", "wikidata", "checked")
    assert ctx.recorded["matched"] == 1 and ctx.other_api_requests == 2


def photos_target(player_id):
    from app.services.name_ko import MatchTarget
    from app.services.player_photos import PlayerNames

    return MatchTarget(player_id, PlayerNames("A. Jashari", "Ardon", "Jashari"),
                       date(2002, 7, 30))


class FakeBatches:
    """Gemini Batch API stand-in. `lose_answer`: the provider accepts the job but the create
    answer is lost (timeout); `hidden`: an accepted job is not listed yet."""

    def __init__(self, answer_for, state="JOB_STATE_SUCCEEDED", usage=(1000, 500, 100),
                 drop=0, cut=0, dup=False, empty_usage=False, no_output=False):
        self.answer_for, self.state, self.usage = answer_for, state, usage
        self.drop, self.cut = drop, cut  # requests without a response / cut at MAX_TOKENS
        self.dup, self.empty_usage, self.no_output = dup, empty_usage, no_output
        self.created, self.listed = [], []
        self.lose_answer = False
        self.hidden = set()

    def create(self, model, requests, display_name):
        from types import SimpleNamespace

        name = f"batches/{len(self.created) + 1}"
        self.created.append((name, model, requests))
        responses = []
        for n, request in enumerate(requests):
            if n < self.drop:
                continue
            ids = [int(i) for i in request.metadata["ids"].split(",")]
            usage = SimpleNamespace(prompt_token_count=self.usage[0],
                                    candidates_token_count=self.usage[1],
                                    thoughts_token_count=self.usage[2])
            if self.empty_usage and n == len(requests) - 1:
                usage = SimpleNamespace(prompt_token_count=None, candidates_token_count=None,
                                        thoughts_token_count=None)
            reason = "MAX_TOKENS" if n < self.drop + self.cut else "STOP"
            responses.append(SimpleNamespace(
                metadata=request.metadata, error=None,
                response=SimpleNamespace(text=self.answer_for(ids), usage_metadata=usage,
                                         candidates=[SimpleNamespace(finish_reason=reason)])))
        if self.dup:  # the first answer comes twice, the copy over the output cap
            copy = SimpleNamespace(**vars(responses[0]))
            copy.response = SimpleNamespace(**vars(responses[0].response))
            copy.response.usage_metadata = SimpleNamespace(
                prompt_token_count=1000, candidates_token_count=4000, thoughts_token_count=5000)
            responses.append(copy)
        dest = None if self.no_output else SimpleNamespace(inlined_responses=responses)
        job = SimpleNamespace(name=name, display_name=display_name, state=self.state,
                              dest=dest)
        self.listed.append(job)
        if self.lose_answer:
            self.hidden.add(name)
            raise TimeoutError("create answer lost")
        return job

    def get(self, name):
        return next(j for j in self.listed if j.name == name)

    def jobs(self, prefix):
        return [j for j in self.listed
                if j.display_name.startswith(prefix) and j.name not in self.hidden]


def _ai_players(session, monkeypatch, count=3):
    from app.models.name_ko import PlayerNameBatch

    PlayerNameBatch.__table__.create(session.connection(), checkfirst=True)
    session.execute(insert(Player).values([
        {"id": NEW + i, "name": f"P. Player{i}", "firstname": "Piotr", "lastname": f"Player{i}",
         "updated_at": NOW} for i in range(count)
    ]))
    monkeypatch.setattr("app.services.name_ko.shown_players",
                        lambda s: {NEW + i: (1, None) for i in range(count)})


def _answer(ids):
    import json as _json

    return _json.dumps([{"id": i, "ko": "피오트르 플레이어", "confidence": "high",
                         "known_usage": False, "note": ""} for i in ids])


# One-off rounds send only approved ids, once per round number (Codex 2026-12-12); a free
# round number and a superset of the test players.
ONE_OFF = 90
APPROVED = ",".join(str(NEW + i) for i in range(200))


def _run(session, batches, **params):
    ctx = JobContext(session=session, params={k: str(v) for k, v in params.items()})
    job.sync_player_names_ai(ctx, batches)
    return ctx


def _approve(session, batches, *, round=ONE_OFF, players=APPROVED, max_usd=1, **params):
    from app.models.sync_run import SyncRun

    approval = _run(session, batches, approve=1, round=round, players=players,
                    max_usd=max_usd, **params)
    session.add(SyncRun(job="player_names_ai", status="succeeded", params=approval.recorded))
    session.flush()


def test_the_ai_job_submits_once_collects_checked_answers_and_their_cost(session, monkeypatch):
    import json as _json

    from app.models.name_ko import PlayerName, PlayerNameBatch

    session.execute(insert(Player).values([
        {"id": NEW, "name": "P. Pardel", "firstname": "Piotr", "lastname": "Pardel",
         "updated_at": NOW},
        {"id": NEW + 1, "name": "J. Foulkes", "firstname": None, "lastname": None,
         "updated_at": NOW},  # initials only: sent since 2026-12-12, read as given
        {"id": NEW + 2, "name": "Noah Donkor", "firstname": None, "lastname": None,
         "updated_at": NOW},
        {"id": NEW + 3, "name": "Pedraza", "firstname": "Alfonso", "lastname": "Pedraza",
         "updated_at": NOW},
    ]))
    PlayerNameBatch.__table__.create(session.connection(), checkfirst=True)
    monkeypatch.setattr("app.services.name_ko.shown_players",
                        lambda s: {NEW + i: (1, None) for i in range(4)})

    def answer(ids):
        assert NEW + 1 in ids
        return _json.dumps([  # a bare list, as the batch test answered
            {"id": NEW, "ko": "피오트르 파르델", "confidence": "high", "known_usage": False,
             "note": ""},
            {"id": NEW + 1, "ko": "제이 포크스", "confidence": "high", "known_usage": False,
             "note": ""},
            {"id": NEW + 2, "ko": "노아 동코르", "confidence": "medium", "known_usage": False,
             "note": "돈코르 가능"},
            {"id": NEW + 3, "ko": "알폰소페드라사", "confidence": "high", "known_usage": True,
             "note": ""},
        ])

    batches = FakeBatches(answer)
    for bad in ("0.001", "nan", "inf", "-1"):
        with pytest.raises((JobPartialFailure, ValueError)):
            _run(session, batches, round=ONE_OFF, players=APPROVED, max_usd=bad)
    assert not batches.created  # over the budget or no budget: nothing sent, nothing kept
    assert session.query(PlayerNameBatch).filter_by(round=ONE_OFF).count() == 0

    _approve(session, batches)
    submit = _run(session, batches, round=ONE_OFF, players=APPROVED, max_usd=1)
    row = session.get(PlayerNameBatch, submit.recorded["display_name"])
    assert (row.state, row.batch_name, row.players) == ("submitted", "batches/1", 4)
    assert [r["ids"] for r in row.requests] == [[NEW, NEW + 1, NEW + 2, NEW + 3]]
    with pytest.raises(JobPartialFailure, match="Not collected yet"):
        _run(session, batches, round=ONE_OFF, players=APPROVED, max_usd=1)
    assert len(batches.created) == 1  # never sent twice

    collect = JobContext(session=session, params={"collect": "1"})
    # one-word name answered with a long name even without a space (rule 3): refused, no row,
    # and the collection ends with a gap (Codex 2026-12-12)
    with pytest.raises(JobPartialFailure, match="missing 1"):
        job.sync_player_names_ai(collect, batches)
    session.expire_all()
    first, third = session.get(PlayerName, NEW), session.get(PlayerName, NEW + 2)
    assert (first.status, first.ai_round, first.note) == ("generated", ONE_OFF, None)
    assert (third.status, third.note) == ("needs_review", "돈코르 가능")
    assert session.get(PlayerName, NEW + 3) is None
    assert session.get(PlayerName, NEW + 1).name_ko == "제이 포크스"
    assert collect.recorded["collected"] == [row.display_name]
    assert collect.recorded["inserted"] == 3
    assert session.get(PlayerNameBatch, row.display_name).result["rule_refused"] == 1
    assert collect.recorded["tokens"] == {"input": 1000, "output": 500, "thoughts": 100}
    assert collect.recorded["cost_usd"] == pytest.approx(0.006)
    row = session.get(PlayerNameBatch, row.display_name)
    assert row.state == "settled" and float(row.cost_usd) == pytest.approx(0.006)
    assert job.round_spent(session, ONE_OFF) == pytest.approx(0.006)


def test_a_lost_create_answer_blocks_until_the_job_is_found_or_abandoned(session, monkeypatch):
    from app.models.name_ko import PlayerNameBatch

    _ai_players(session, monkeypatch)
    batches = FakeBatches(_answer)
    _approve(session, batches)
    batches.lose_answer = True
    with pytest.raises(TimeoutError):
        _run(session, batches, round=ONE_OFF, players=APPROVED, max_usd=1)
    batches.lose_answer = False
    lost = session.query(PlayerNameBatch).filter_by(round=ONE_OFF).one()
    assert lost.state == "submitting"  # the intent was kept before sending
    # accepted by the provider but not listed yet: no second job
    with pytest.raises(JobPartialFailure, match="answer lost"):
        _run(session, batches, round=ONE_OFF, players=APPROVED, max_usd=1)
    assert len(batches.created) == 1
    # the reserve of the unclear job counts against the round budget
    assert job.round_spent(session, ONE_OFF) == pytest.approx(float(lost.reserved_usd))

    batches.hidden.clear()  # now listed: collect finds and settles it
    collect = _run(session, batches, collect=1)
    assert collect.recorded["inserted"] == 3
    assert session.get(PlayerNameBatch, lost.display_name).state == "settled"

    # a submission never listed: abandoned only a day after it was written
    from datetime import timedelta

    session.execute(insert(PlayerNameBatch).values(
        display_name="kicktab-names-r3-never", round=ONE_OFF, state="submitting", requests=[],
        players=0, expected_usd=0, reserved_usd=0.5,
        created_at=datetime.now(UTC) - timedelta(hours=1)))
    with pytest.raises(JobPartialFailure, match="answer lost"):
        _run(session, batches, round=ONE_OFF, players=APPROVED, max_usd=1)
    with pytest.raises(JobPartialFailure, match="wait"):
        _run(session, batches, abandon="kicktab-names-r3-never")
    session.query(PlayerNameBatch).filter_by(display_name="kicktab-names-r3-never").update(
        {"created_at": datetime.now(UTC) - timedelta(hours=25)})
    _run(session, batches, abandon="kicktab-names-r3-never")
    assert session.get(PlayerNameBatch, "kicktab-names-r3-never").state == "abandoned"
    # its reserve still counts against the round
    assert job.round_spent(session, ONE_OFF) == pytest.approx(
        float(session.get(PlayerNameBatch, lost.display_name).cost_usd) + 0.5)


def test_an_abandoned_job_that_shows_up_is_linked_back_not_sent_again(session, monkeypatch):
    from datetime import timedelta

    from app.models.name_ko import PlayerName, PlayerNameBatch

    _ai_players(session, monkeypatch)
    batches = FakeBatches(_answer)
    _approve(session, batches)
    batches.lose_answer = True
    with pytest.raises(TimeoutError):
        _run(session, batches, round=ONE_OFF, players=APPROVED, max_usd=1)
    batches.lose_answer = False
    lost = session.query(PlayerNameBatch).filter_by(round=ONE_OFF).one()
    lost.created_at = datetime.now(UTC) - timedelta(hours=25)
    session.commit()
    _run(session, batches, abandon=lost.display_name)  # still hidden: abandoned
    batches.hidden.clear()  # ... and then it appears
    with pytest.raises(JobPartialFailure, match="Not collected yet"):
        _run(session, batches, round=ONE_OFF, players=APPROVED, max_usd=1)
    assert len(batches.created) == 1  # linked back, nothing sent again
    _run(session, batches, collect=1)
    assert session.get(PlayerNameBatch, lost.display_name).state == "settled"
    assert session.get(PlayerName, NEW).status == "generated"


@pytest.mark.parametrize("fault", ["dup", "empty_usage", "no_output"])
def test_unknown_billing_keeps_the_reserve_and_blocks_until_confirmed(session, monkeypatch,
                                                                      fault):
    from app.models.name_ko import PlayerNameBatch

    _ai_players(session, monkeypatch, count=100)  # two requests
    batches = FakeBatches(_answer, **{fault: True})
    _approve(session, batches, max_usd=5)
    submit = _run(session, batches, round=ONE_OFF, players=APPROVED, max_usd=5)
    with pytest.raises(JobPartialFailure, match="to check"):
        _run(session, batches, collect=1)
    row = session.get(PlayerNameBatch, submit.recorded["display_name"])
    result = row.result
    assert row.state == "settled" and result["needs_check"]
    reserve = {r["key"]: r["reserved_usd"] for r in row.requests}
    if fault == "no_output":  # finished without output: every request keeps its reserve
        assert result["no_response"] == 2
        assert result["held_usd"] == pytest.approx(sum(reserve.values()), abs=1e-4)
    elif fault == "dup":  # the duplicate's cap breach is not lost behind the other copy
        assert result["duplicates"] == 1 and result["over_cap"] == 1
    else:
        assert result["usage_unknown"] == 1 and result["inserted"] == 100
    assert job.round_spent(session, ONE_OFF) == pytest.approx(
        float(row.cost_usd) + result["held_usd"], abs=1e-4)
    if fault == "dup":
        return  # over the cap: blocked for good (code change needed)
    with pytest.raises(JobPartialFailure, match="unconfirmed gaps"):
        _run(session, batches, round=ONE_OFF, players=APPROVED, max_usd=5)
    _run(session, batches, confirm=row.display_name)
    # confirmed: the next one may go
    _approve(session, batches, round=ONE_OFF + 1, max_usd=5)
    after = _run(session, batches, round=ONE_OFF + 1, players=APPROVED, max_usd=5)
    # stored players are not asked again; players without an answer are
    assert after.recorded["players"] == (100 if fault == "no_output" else 0)
    assert len(batches.created) == (2 if fault == "no_output" else 1)


def test_cut_missing_and_over_cap_answers_are_not_stored(session, monkeypatch):
    from app.models.name_ko import PlayerName, PlayerNameBatch

    _ai_players(session, monkeypatch, count=150)  # three requests
    batches = FakeBatches(_answer, state="JOB_STATE_PARTIALLY_SUCCEEDED",
                          usage=(1000, 3000, 6000), drop=1, cut=1)
    _approve(session, batches, max_usd=5)
    submit = _run(session, batches, round=ONE_OFF, players=APPROVED, max_usd=5)
    with pytest.raises(JobPartialFailure, match="gaps"):
        _run(session, batches, collect=1)
    row = session.get(PlayerNameBatch, submit.recorded["display_name"])
    assert row.state == "settled"  # settled with the names, gaps recorded
    result = row.result
    assert (result["no_response"], result["not_stopped"], result["inserted"]) == (1, 1, 50)
    assert result["missing"] == 100 and result["over_cap"] == 2
    assert result["needs_check"] and result["held_usd"] > 0  # no response: billing unknown
    assert session.get(PlayerName, NEW) is None  # first request had no response
    assert session.get(PlayerName, NEW + 50) is None  # second was cut (MAX_TOKENS)
    assert session.get(PlayerName, NEW + 100).status == "generated"
    # a response above the output cap: the cap does not hold, nothing more is sent
    with pytest.raises(JobPartialFailure, match="cap does not hold"):
        _run(session, batches, round=ONE_OFF, players=APPROVED, max_usd=5)
    assert len(batches.created) == 1


def test_team_names_are_submitted_settled_and_shown(session, monkeypatch):
    import json as _json

    from sqlalchemy import select

    from app.models.name_ko import PlayerNameBatch, TeamNameKo
    from app.models.reference import Team
    from app.services.name_ko import team_names_ko

    PlayerNameBatch.__table__.create(session.connection(), checkfirst=True)
    session.execute(insert(Team).values([
        {"id": NEW, "name_en": "Watford", "updated_at": NOW},
        {"id": NEW + 1, "name_en": "Hemelingen", "updated_at": NOW},
    ]))
    monkeypatch.setattr("app.sync.name_ko.team_targets", lambda s: [
        {"id": NEW, "name": "Watford", "country": "England"},
        {"id": NEW + 1, "name": "Hemelingen", "country": "Germany"},
        {"id": NEW + 2, "name": "Jersey Bulls", "country": None},  # transfer club, no row
    ])

    def answer(ids):
        return _json.dumps({"teams": [
            {"id": NEW, "ko": "왓퍼드", "confidence": "high", "known_usage": True, "note": ""},
            {"id": NEW + 1, "ko": "헤멜링겐", "confidence": "medium", "known_usage": False,
             "note": ""},
            {"id": NEW + 2, "ko": "저지 불스", "confidence": "high", "known_usage": False,
             "note": ""},
        ]})

    batches = FakeBatches(answer)
    _approve(session, batches, max_usd=50, teams=1)
    submit = _run(session, batches, round=ONE_OFF)
    assert submit.recorded["kind"] == "team"
    request = batches.created[0][2][0]
    assert request.metadata["kind"] == "team" and "팀 목록" in request.contents
    _run(session, batches, collect=1)
    session.expire_all()
    assert session.get(TeamNameKo, NEW).status == "generated"
    assert session.get(TeamNameKo, NEW + 2).name_en == "Jersey Bulls"
    # shown: confident names, also for a club outside `teams`; not the one to review
    assert team_names_ko(session, [NEW, NEW + 1, NEW + 2]) == {NEW: "왓퍼드",
                                                               NEW + 2: "저지 불스"}
    team = session.scalars(select(Team).where(Team.id == NEW)).one()
    assert team.korean_name == "왓퍼드"


def _daily_players(session, monkeypatch, read_at):
    """NEW..NEW+5 shown: 0·1 new without a row, 2 new with a row to review, 3 new with a
    'no name' row, 4 without a row but its profile read long ago (an old player), 5 new
    without a row, stored whole by another job so its profile was never read."""
    from app.models.name_ko import PlayerName, PlayerNameBatch

    PlayerNameBatch.__table__.create(session.connection(), checkfirst=True)
    session.execute(insert(Player).values([
        {"id": NEW + i, "name": f"P. Player{i}", "firstname": "Piotr", "lastname": f"Pl{i}",
         "profile_checked_at": read_at if i < 4 else datetime(2026, 11, 1, tzinfo=UTC),
         "updated_at": NOW} for i in range(5)
    ]))
    session.execute(insert(Player).values(
        id=NEW + 5, name="P. Player5", firstname="Piotr", lastname="Pl5",
        birth_date=date(2000, 1, 5), profile_checked_at=None, updated_at=NOW))
    session.execute(insert(PlayerName).values([
        {"player_id": NEW + 2, "name_en": "P. Player2", "name_ko": "피오트르", "source": "ai",
         "status": "needs_review", "updated_at": NOW},
        {"player_id": NEW + 3, "name_en": "P. Player3", "name_ko": None, "source": "none",
         "status": "needs_review", "updated_at": NOW},
    ]))
    monkeypatch.setattr("app.services.name_ko.shown_players",
                        lambda s: {NEW + i: (3, None) for i in range(6)})
    monkeypatch.setattr(job, "coach_targets", lambda s: [])  # coaches: their own test


def _set_real_jobs_aside(session):
    """The real ledger (shared DB) is not the test's: every test starts from an empty one, so
    the month's spend, open jobs and unconfirmed gaps are the test's own (Codex N7). Rolled
    back."""
    session.execute(text("DELETE FROM player_name_batches"))


def _free_lock():
    from contextlib import contextmanager

    @contextmanager
    def lock(name):
        yield True

    return lock


def test_the_monthly_round_rules_cannot_be_changed_by_parameters(session, monkeypatch):
    from app.models.name_ko import PlayerNameBatch

    _daily_players(session, monkeypatch, datetime.now(UTC))
    batches = FakeBatches(_answer)
    for extra in ({"max_usd": 50}, {"since": "2020-01-01"}, {"teams": 1}, {"limit": 1}):
        with pytest.raises(ValueError, match="takes no"):
            _run(session, batches, round=job.DAILY_ROUND, **extra)
    with pytest.raises(ValueError, match="not submission parameters"):
        _run(session, batches, round=ONE_OFF, players=APPROVED, max_usd=5, since="2020-01-01")
    assert not batches.created
    assert session.query(PlayerNameBatch).filter_by(round=job.DAILY_ROUND).count() == 0


def test_the_month_counts_jobs_sent_settled_or_still_open_in_it(session):
    from app.models.name_ko import PlayerNameBatch

    PlayerNameBatch.__table__.create(session.connection(), checkfirst=True)
    dec, nov = datetime(2026, 12, 1, tzinfo=UTC), datetime(2026, 11, 30, 23, tzinfo=UTC)

    def row(name, state, created, updated, cost=0.1, reserved=0.5):
        session.add(PlayerNameBatch(display_name=f"t-{name}", round=9, state=state,
                                    batch_name=f"batches/t-{name}", requests=[], players=1,
                                    expected_usd=0.1, reserved_usd=reserved,
                                    cost_usd=cost if state == "settled" else None,
                                    created_at=created, updated_at=updated))

    row("old", "settled", datetime(2026, 11, 2, tzinfo=UTC), datetime(2026, 11, 2, tzinfo=UTC))
    row("late", "settled", nov, datetime(2026, 12, 1, 2, tzinfo=UTC), cost=0.2)  # 30th → 1st
    row("open", "submitted", nov, nov)  # sent last month, not collected: whole reserve
    row("gone", "abandoned", datetime(2026, 10, 1, tzinfo=UTC), datetime(2026, 10, 2, tzinfo=UTC))
    row("now", "settled", datetime(2026, 12, 3, tzinfo=UTC), datetime(2026, 12, 3, tzinfo=UTC))
    session.flush()
    assert job.round_spent(session, 9, dec) == pytest.approx(0.2 + 0.5 + 0.5 + 0.1)
    assert job.round_spent(session, 9) == pytest.approx(0.1 + 0.2 + 0.5 + 0.5 + 0.1)


def test_the_daily_run_is_off_until_approved_and_never_caught_up(monkeypatch):
    from apscheduler.schedulers.background import BackgroundScheduler

    from app.config import settings
    from app.sync import scheduler as sched
    from app.sync.registry import JOBS

    spec = JOBS["player_names_daily"]
    monkeypatch.setattr(settings, "names_daily_enabled", False)
    assert spec.precheck(None, {}) is False
    monkeypatch.setattr(settings, "names_daily_enabled", True)
    assert spec.precheck(None, {}) is True
    scheduler = BackgroundScheduler(timezone="UTC")
    scheduler.add_job(print, id="player_names_daily", **dict(spec.schedule))
    # Never run: a deploy must not start it before its 16:20 KST slot.
    assert sched.catch_up_overdue(scheduler, {}, datetime.now(UTC)) == []


def test_the_daily_run_sends_only_new_players_without_a_row(session, monkeypatch):
    from app.models.name_ko import PlayerName, PlayerNameBatch

    _daily_players(session, monkeypatch, datetime.now(UTC))
    called = []
    monkeypatch.setattr(
        job, "sync_player_profiles",
        lambda c, *, without_name_row: called.append(("p", without_name_row)),
    )

    def wikidata(c, w):  # finds a name for NEW+1 after the candidates were known
        called.append(("w", c.params))
        if c.session.get(PlayerName, NEW + 1) is None:
            c.session.execute(insert(PlayerName).values(
                player_id=NEW + 1, name_en="P. Player1", name_ko="피오트르 위키",
                source="wikidata", status="checked", updated_at=NOW))

    monkeypatch.setattr(job, "sync_player_names_wikidata", wikidata)
    real = job.round_spent(session, job.DAILY_ROUND, job.month_start(datetime.now(UTC)))
    monkeypatch.setattr(job, "DAILY_MONTHLY_USD", real + 1.0)
    batches = FakeBatches(_answer)
    ctx = JobContext(session=session, params={})
    job.sync_player_names_daily(ctx, batches, object(), _free_lock())
    assert [c[0] for c in called][:2] == ["p", "w"] and called[1][1]["new"] == "1"
    assert called[0][1] is True
    sent = [int(i) for i in batches.created[0][2][0].metadata["ids"].split(",")]
    # not the Wikidata one, the rows to review, nor the old player; the one stored whole is
    assert sent == [NEW, NEW + 5]
    row = session.get(PlayerNameBatch, ctx.recorded["steps"]["ai"]["display_name"])
    assert row.round == job.DAILY_ROUND

    # next day: collected first; the Wikidata name is kept, nothing left to send
    ctx = JobContext(session=session, params={})
    job.sync_player_names_daily(ctx, batches, object(), _free_lock())
    assert ctx.recorded["steps"]["collect"]["inserted"] == 2
    assert session.get(PlayerName, NEW).ai_round == job.DAILY_ROUND
    assert session.get(PlayerName, NEW + 5).ai_round == job.DAILY_ROUND
    assert session.get(PlayerName, NEW + 1).name_ko == "피오트르 위키"
    assert len(batches.created) == 1


def test_the_daily_run_refuses_past_the_month_and_a_backlog(session, monkeypatch):
    _daily_players(session, monkeypatch, datetime.now(UTC))
    monkeypatch.setattr(job, "sync_player_profiles", lambda c, *, without_name_row: None)
    monkeypatch.setattr(job, "sync_player_names_wikidata", lambda c, w: None)
    month = job.month_start(datetime.now(UTC))
    batches = FakeBatches(_answer)
    monkeypatch.setattr(job, "DAILY_MONTHLY_USD",
                        job.round_spent(session, job.DAILY_ROUND, month) + 0.001)
    with pytest.raises(JobPartialFailure, match="ai"):
        job.sync_player_names_daily(JobContext(session=session, params={}), batches,
                                    object(), _free_lock())
    assert not batches.created
    # More than a day's share: the rest waits for the next run instead of stopping the job.
    monkeypatch.setattr(job, "DAILY_MONTHLY_USD", 100.0)
    monkeypatch.setattr(job, "DAILY_MAX_PLAYERS", 1)
    monkeypatch.setattr(job, "coach_targets", lambda s: [])
    ctx = JobContext(session=session, params={})
    job.sync_player_names_daily(ctx, batches, object(), _free_lock())
    step = ctx.recorded["steps"]["ai"]
    assert (step["players"], step["players_waiting"]) == (1, 2)
    [first] = [r.metadata["ids"] for r in batches.created[0][2]]
    # The two not sent come first now, the one sent without an answer yet last.
    left = [p["id"] for p in job.daily_targets(session, job.times_asked(session))]
    assert len(left) == 3 and left[-1] == int(first)

    from contextlib import contextmanager

    @contextmanager
    def busy(name):
        yield False

    ctx = JobContext(session=session, params={})
    job.sync_player_names_daily(ctx, batches, object(), busy)
    assert ctx.recorded["steps"]["ai"].startswith("skipped")


def test_event_ids_are_filled_only_on_a_one_to_one_match(session):
    from sqlalchemy import select

    from app.models.match_detail import FixtureDetail, FixtureEvent
    from app.services.match_detail import fill_event_ids

    fixture = session.scalar(text("SELECT fixture_id FROM fixture_events LIMIT 1"))
    session.execute(text("DELETE FROM fixture_events WHERE fixture_id = :f"), {"f": fixture})
    base = {"fixture_id": fixture, "extra": None, "team_id": 50, "comments": None,
            "detail": "Normal Goal", "type": "Goal"}
    session.execute(insert(FixtureEvent), [
        {**base, "seq": 0, "elapsed": 10, "player_name": "E. Haaland", "player_id": None,
         "assist_name": "P. Foden", "assist_id": None},
        {**base, "seq": 1, "elapsed": 50, "player_name": "P. Foden", "player_id": 631,
         "assist_name": None, "assist_id": None},
    ])
    detail = session.get(FixtureDetail, fixture)
    kept = (detail.lineups, detail.players, detail.statistics) if detail else None

    def provider(first_id=1100, foden=631, elapsed=10):
        return [
            {"time": {"elapsed": elapsed, "extra": None}, "team": {"id": 50},
             "player": {"id": first_id, "name": "E. Haaland"},
             "assist": {"id": 631, "name": "P. Foden"}, "type": "Goal",
             "detail": "Normal Goal", "comments": None},
            {"time": {"elapsed": 50, "extra": None}, "team": {"id": 50},
             "player": {"id": foden, "name": "P. Foden"}, "assist": {"id": None, "name": None},
             "type": "Goal", "detail": "Normal Goal", "comments": None},
        ]

    def ids():
        session.flush()
        return [(e.player_id, e.assist_id) for e in session.scalars(
            select(FixtureEvent).where(FixtureEvent.fixture_id == fixture)
            .order_by(FixtureEvent.seq))]

    assert fill_event_ids(session, fixture, []) == "empty"
    assert fill_event_ids(session, fixture, provider()[:1]) == "mismatch"  # one missing
    assert fill_event_ids(session, fixture, provider(elapsed=11)) == "mismatch"
    assert fill_event_ids(session, fixture, provider(foden=999)) == "mismatch"  # stored id
    assert ids() == [(None, None), (631, None)]  # untouched by all of these
    assert fill_event_ids(session, fixture, provider()) == "filled"
    assert ids() == [(1100, 631), (631, None)]
    assert fill_event_ids(session, fixture, provider()) == "unchanged"
    if kept is not None:
        session.refresh(detail)
        assert (detail.lineups, detail.players, detail.statistics) == kept


def test_event_ids_pair_regardless_of_the_provider_s_order_but_never_ambiguously(session):
    from sqlalchemy import select

    from app.models.match_detail import FixtureEvent
    from app.services.match_detail import fill_event_ids

    fixture = session.scalar(text("SELECT fixture_id FROM fixture_events LIMIT 1"))
    session.execute(text("DELETE FROM fixture_events WHERE fixture_id = :f"), {"f": fixture})
    base = {"fixture_id": fixture, "extra": None, "team_id": 50, "comments": None,
            "type": "subst", "elapsed": 60, "player_id": None, "assist_id": None}
    session.execute(insert(FixtureEvent), [
        {**base, "seq": 0, "detail": "Substitution 1", "player_name": "A. One",
         "assist_name": "B. Two"},
        {**base, "seq": 1, "detail": "Substitution 2", "player_name": "C. Three",
         "assist_name": "D. Four"},
        {**base, "seq": 2, "type": "Card", "detail": "Yellow Card", "player_name": "E. Five",
         "assist_name": None},
        {**base, "seq": 3, "type": "Card", "detail": "Yellow Card", "player_name": "E. Five",
         "assist_name": None},
    ])

    def event(detail, player, assist=None, kind="subst"):
        return {"time": {"elapsed": 60, "extra": None}, "team": {"id": 50},
                "player": {"id": player[0], "name": player[1]},
                "assist": {"id": assist[0] if assist else None,
                           "name": assist[1] if assist else None},
                "type": kind, "detail": detail, "comments": None}

    # listed in another order and numbered again by the provider (2026-12-13)
    subs = [event("Substitution 1", (3, "C. Three"), (4, "D. Four")),
            event("Substitution 2", (1, "A. One"), (2, "B. Two"))]
    # the two identical cards answer with two different ids: which is which is unknown
    cards = [event("Yellow Card", (5, "E. Five"), kind="Card"),
             event("Yellow Card", (6, "E. Five"), kind="Card")]
    assert fill_event_ids(session, fixture, subs + cards[:1]) == "mismatch"  # one missing
    changed = [{**cards[0], "comments": "Time Wasting"}, cards[1]]  # corrected afterwards
    assert fill_event_ids(session, fixture, subs + changed) == "mismatch"
    assert fill_event_ids(session, fixture, cards + subs) == "filled"
    session.flush()
    assert [(e.player_id, e.assist_id) for e in session.scalars(
        select(FixtureEvent).where(FixtureEvent.fixture_id == fixture)
        .order_by(FixtureEvent.seq))] == [(1, 2), (3, 4), (None, None), (None, None)]


def test_an_operator_fix_is_locked_against_every_later_run(session, monkeypatch):
    from app.models.name_ko import PlayerName
    from app.services.name_ko import AiName, player_names_ko, save_ai_name, save_wikidata_name

    session.execute(insert(Player).values(id=NEW, name="E. Haaland", updated_at=NOW))
    session.execute(insert(PlayerName).values(
        player_id=NEW, name_en="E. Haaland", name_ko="이 할란", source="ai",
        status="needs_review", updated_at=NOW))
    ctx = JobContext(session=session, params={"player": str(NEW), "ko": "엘링  홀란"})
    job.sync_player_name_set(ctx)
    assert ctx.recorded["before"]["name_ko"] == "이 할란"
    for bad in ("Haaland", "", "가" * 26):
        with pytest.raises(ValueError):
            job.sync_player_name_set(JobContext(session=session,
                                                params={"player": str(NEW), "ko": bad}))
    assert not save_wikidata_name(session, NEW, "E. Haaland", "Q1", "엘링 홀란드", NOW)
    item = AiName(id=NEW, ko="에어링 할란", confidence="high", known_usage=False, note="")
    assert save_ai_name(session, NEW, "E. Haaland", item, 5, NOW) is None
    row = session.get(PlayerName, NEW)
    assert (row.name_ko, row.source, row.status, row.locked) == (
        "엘링 홀란", "operator", "confirmed", True)
    assert player_names_ko(session, [NEW]) == {NEW: "엘링 홀란"}


def test_a_name_to_review_is_shown_for_players_not_for_teams(session):
    from app.models.name_ko import PlayerName, TeamNameKo
    from app.services.name_ko import player_names_ko, team_names_ko

    session.execute(insert(Player).values(id=NEW, name="V. Torp", updated_at=NOW))
    session.execute(insert(PlayerName).values(
        player_id=NEW, name_en="V. Torp", name_ko="브이 토르프", source="ai",
        status="needs_review", updated_at=NOW))
    session.execute(insert(TeamNameKo).values(
        team_id=NEW, name_en="Hemelingen", name_ko="헤멜링겐", source="ai",
        status="needs_review", updated_at=NOW))
    assert player_names_ko(session, [NEW]) == {NEW: "브이 토르프"}
    assert team_names_ko(session, [NEW]) == {}


def test_the_cleanup_round_adds_lineup_only_players_and_reads_initials(session, monkeypatch):
    from app.models.name_ko import PlayerName, PlayerNameBatch

    PlayerNameBatch.__table__.create(session.connection(), checkfirst=True)
    session.execute(insert(Player).values(id=NEW, name="J. Smith", updated_at=NOW))
    monkeypatch.setattr("app.services.name_ko.shown_players", lambda s: {
        NEW: (3, "J. Smith"), NEW + 1: (3, "K. Lineup"), NEW + 2: (3, None)})

    def answer(ids):
        import json as _json

        ko = {NEW: "제이 스미스", NEW + 1: "케빈 라인업"}  # the second invents a first name
        return _json.dumps([{"id": i, "ko": ko[i], "confidence": "high",
                             "known_usage": False, "note": ""} for i in ids])

    batches = FakeBatches(answer)
    _approve(session, batches, max_usd=50)
    submit = _run(session, batches, round=ONE_OFF, players=APPROVED, max_usd=50)
    assert submit.recorded["players_added"] == 1  # K. Lineup; no name at all: left out
    added = session.get(Player, NEW + 1)
    assert (added.name, added.profile_checked_at) == ("K. Lineup", None)
    sent = [int(i) for i in batches.created[0][2][0].metadata["ids"].split(",")]
    assert sent == [NEW, NEW + 1]
    _run(session, batches, collect=1)
    assert session.get(PlayerName, NEW).status == "generated"
    corrected = session.get(PlayerName, NEW + 1)  # the invented first name is read as given
    assert (corrected.name_ko, corrected.status) == ("케이 라인업", "needs_review")
    assert "이니셜 교정" in corrected.note


def test_one_off_rounds_send_only_the_approved_players_once(session, monkeypatch):
    _ai_players(session, monkeypatch)
    batches = FakeBatches(_answer)
    for missing in ({}, {"players": ""}, {"players": "0"}):
        with pytest.raises(ValueError, match="players="):
            _run(session, batches, approve=1, round=ONE_OFF, max_usd=1, **missing)
    with pytest.raises(ValueError, match="players"):
        _run(session, batches, round=job.DAILY_ROUND, players=str(NEW))
    for closed in (1, 2, 3, job.CLEANUP_ROUND):  # finished rounds are never opened again
        with pytest.raises(ValueError, match="closed"):
            _run(session, batches, round=closed, players=str(NEW), max_usd=50)
    with pytest.raises(ValueError, match="no recorded approval"):
        _run(session, batches, round=ONE_OFF, players=str(NEW), max_usd=1)
    approved = f"{NEW},{NEW + 1}"
    _approve(session, batches, players=approved)
    with pytest.raises(ValueError, match="already has an approval"):
        _approve(session, batches, players=str(NEW + 2))
    for changed in ({"players": str(NEW + 2)}, {"max_usd": 2}, {"teams": 1}):
        with pytest.raises(ValueError, match="does not match"):
            _run(session, batches, round=ONE_OFF, **changed)
    submit = _run(session, batches, round=ONE_OFF)
    sent = [int(i) for i in batches.created[0][2][0].metadata["ids"].split(",")]
    assert sent == [NEW, NEW + 1]  # NEW + 2 has no row either, but was not approved
    assert submit.recorded["approved"] == 2
    _run(session, batches, collect=1)
    with pytest.raises(ValueError, match="already sent"):  # sent once, even for new ids
        _run(session, batches, round=ONE_OFF)
    _approve(session, batches, round=ONE_OFF + 1, players=approved)
    again = _run(session, batches, round=ONE_OFF + 1)
    assert again.recorded["players"] == 0 and len(batches.created) == 1  # all named


def test_an_abandoned_attempt_still_counts_against_the_fixed_budget(session, monkeypatch):
    from datetime import timedelta

    from app.models.name_ko import PlayerNameBatch

    _ai_players(session, monkeypatch)
    batches = FakeBatches(_answer)
    _approve(session, batches, max_usd=0.1)
    batches.lose_answer = True
    with pytest.raises(TimeoutError):
        _run(session, batches, round=ONE_OFF)
    pending = session.query(PlayerNameBatch).filter_by(round=ONE_OFF).one()
    pending.created_at = datetime.now(UTC) - timedelta(hours=25)
    session.commit()
    _run(session, batches, abandon=pending.display_name)
    with pytest.raises(JobPartialFailure, match="exceeds max_usd"):
        _run(session, batches, round=ONE_OFF)
    with pytest.raises(ValueError, match="does not match"):
        _run(session, batches, round=ONE_OFF, max_usd=1)
    assert len(batches.created) == 1


def test_an_expanded_initial_is_corrected_or_refused_never_shown_as_answered(session):
    from app.models.name_ko import PlayerName
    from app.services.name_ko import AiName, save_ai_name

    def item(i, ko):
        return AiName(id=i, ko=ko, confidence="high", known_usage=False, note="")

    session.execute(insert(Player).values([
        {"id": NEW + i, "name": n, "updated_at": NOW}
        for i, n in enumerate(("J. Smith", "J. A. Morante", "J. Ortega"))]))
    assert save_ai_name(session, NEW, "J. Smith", item(NEW, "존 스미스"), 5, NOW) \
        == "needs_review"
    row = session.get(PlayerName, NEW)
    assert (row.name_ko, row.confidence) == ("제이 스미스", "low")
    assert row.note == "이니셜 교정(답 '존 스미스')"
    # two initials, two words: nothing left to read as the surname -> no row, asked again
    assert save_ai_name(session, NEW + 1, "J. A. Morante", item(NEW + 1, "호세 모란테"), 5,
                        NOW) == "refused"
    assert session.get(PlayerName, NEW + 1) is None
    assert save_ai_name(session, NEW + 2, "J. Ortega", item(NEW + 2, "제이 오르테가"), 5,
                        NOW) == "generated"


def test_wikidata_writes_keep_locked_and_operator_rows_in_the_statement(session, monkeypatch):
    from app.models.name_ko import PlayerName
    from app.services.name_ko import remember_item, save_wikidata_name

    session.execute(insert(Player).values([
        {"id": NEW + i, "name": f"P. Player{i}", "updated_at": NOW} for i in range(3)]))
    session.execute(insert(PlayerName).values([
        {"player_id": NEW, "name_en": "P. Player0", "name_ko": "운영자", "source": "operator",
         "status": "confirmed", "locked": True, "updated_at": NOW},
        {"player_id": NEW + 1, "name_en": "P. Player1", "name_ko": "검수", "source": "ai",
         "status": "checked", "locked": True, "updated_at": NOW},
        {"player_id": NEW + 2, "name_en": "P. Player2", "name_ko": "에이아이", "source": "ai",
         "status": "generated", "locked": False, "updated_at": NOW},
    ]))
    session.flush()
    # the rule holds in the write itself: no earlier read can let a later lock through
    monkeypatch.setattr(session, "get", lambda *a, **k: None)
    later = datetime(2027, 1, 1, tzinfo=UTC)
    for i in range(3):
        remember_item(session, NEW + i, f"P. Player{i}", f"Q{i}", later)
    assert not save_wikidata_name(session, NEW, "P. Player0", "Q9", "피 플레이어", later)
    assert not save_wikidata_name(session, NEW + 1, "P. Player1", "Q9", "피 플레이어", later)
    assert save_wikidata_name(session, NEW + 2, "P. Player2", "Q9", "피 플레이어", later)
    session.expire_all()
    rows = {r.player_id: r for r in session.query(PlayerName).filter(
        PlayerName.player_id.in_([NEW, NEW + 1, NEW + 2]))}
    assert [(rows[NEW + i].name_ko, rows[NEW + i].wikidata_qid) for i in range(3)] == [
        ("운영자", None), ("검수", None), ("피 플레이어", "Q9")]
    assert rows[NEW].updated_at == rows[NEW + 1].updated_at  # untouched


def test_an_event_id_is_not_written_to_a_timeline_replaced_after_the_comparison(
        session, monkeypatch):
    from sqlalchemy import select

    import app.services.match_detail as md
    from app.models.match_detail import FixtureEvent

    fixture = session.scalar(text("SELECT fixture_id FROM fixture_events LIMIT 1"))
    session.execute(text("DELETE FROM fixture_events WHERE fixture_id = :f"), {"f": fixture})
    session.execute(insert(FixtureEvent).values(
        fixture_id=fixture, seq=0, elapsed=10, extra=None, team_id=50, player_name="Player A",
        player_id=None, assist_name=None, assist_id=None, type="Goal", detail="Normal Goal",
        comments=None))
    real_update = md.update

    def replaced_first(table):  # another job replaces the timeline between check and write
        session.execute(text("UPDATE fixture_events SET player_name = 'Player B'"
                             " WHERE fixture_id = :f"), {"f": fixture})
        return real_update(table)

    monkeypatch.setattr(md, "update", replaced_first)
    answer = [{"time": {"elapsed": 10, "extra": None}, "team": {"id": 50},
               "player": {"id": 1100, "name": "Player A"}, "assist": {"id": None, "name": None},
               "type": "Goal", "detail": "Normal Goal", "comments": None}]
    assert md.fill_event_ids(session, fixture, answer) == "unchanged"
    row = session.scalar(select(FixtureEvent).where(FixtureEvent.fixture_id == fixture))
    assert (row.player_name, row.player_id) == ("Player B", None)


def test_players_of_any_season_s_timeline_of_an_active_competition_are_shown(session):
    from app.models.match_detail import FixtureEvent
    from app.services.name_ko import shown_players

    fixture = session.scalar(text(
        "SELECT f.id FROM fixtures f JOIN competitions c ON c.id = f.competition_id AND c.active"
        " WHERE NOT EXISTS (SELECT 1 FROM competition_seasons s WHERE s.competition_id ="
        " f.competition_id AND s.season = f.season AND s.is_current) LIMIT 1"))
    if fixture is None:
        pytest.skip("no past-season fixture stored")
    session.execute(insert(FixtureEvent).values(
        fixture_id=fixture, seq=900, elapsed=10, extra=None, team_id=50,
        player_name="Old Scorer", player_id=NEW, assist_name="Old Helper", assist_id=NEW + 1,
        type="Goal", detail="Normal Goal", comments=None))
    shown = shown_players(session)
    assert shown[NEW][1] == "Old Scorer" and shown[NEW + 1][1] == "Old Helper"


def test_an_event_id_is_not_written_when_the_other_id_changed_after_the_comparison(
        session, monkeypatch):
    from sqlalchemy import select

    import app.services.match_detail as md
    from app.models.match_detail import FixtureEvent

    fixture = session.scalar(text("SELECT fixture_id FROM fixture_events LIMIT 1"))
    session.execute(text("DELETE FROM fixture_events WHERE fixture_id = :f"), {"f": fixture})
    session.execute(insert(FixtureEvent).values(
        fixture_id=fixture, seq=0, elapsed=10, extra=None, team_id=50, player_name="Player A",
        player_id=None, assist_name="Player C", assist_id=None, type="Goal",
        detail="Normal Goal", comments=None))
    real_update = md.update
    calls = []

    def other_id_set_first(table):  # another job stores a scorer id the answer contradicts
        if not calls:
            session.execute(text("UPDATE fixture_events SET player_id = 222"
                                 " WHERE fixture_id = :f"), {"f": fixture})
        calls.append(1)
        return real_update(table)

    monkeypatch.setattr(md, "update", other_id_set_first)
    answer = [{"time": {"elapsed": 10, "extra": None}, "team": {"id": 50},
               "player": {"id": 111, "name": "Player A"},
               "assist": {"id": 333, "name": "Player C"},
               "type": "Goal", "detail": "Normal Goal", "comments": None}]
    assert md.fill_event_ids(session, fixture, answer) == "unchanged"
    row = session.scalar(select(FixtureEvent).where(FixtureEvent.fixture_id == fixture))
    assert (row.player_id, row.assist_id) == (222, None)


def test_an_event_refresh_preserves_ids_only_on_a_unique_compatible_event(session):
    from sqlalchemy import select

    from app.models.match_detail import FixtureEvent
    from app.services.match_detail import fill_event_ids, save_events

    fixture = session.scalar(text("SELECT fixture_id FROM fixture_events LIMIT 1"))

    def event(elapsed, player_id=None, assist_id=None):
        return {"time": {"elapsed": elapsed}, "team": {"id": 50},
                "player": {"id": player_id, "name": "Player A"},
                "assist": {"id": assist_id, "name": "Player B"},
                "type": "Goal", "detail": "Normal Goal"}

    def ids():
        return [tuple(row) for row in session.execute(
            select(FixtureEvent.player_id, FixtureEvent.assist_id)
            .where(FixtureEvent.fixture_id == fixture).order_by(FixtureEvent.seq))]

    save_events(session, fixture, [event(10), event(15)])
    assert fill_event_ids(session, fixture, [event(10, 111, 222), event(15, 333, 444)]) == "filled"
    save_events(session, fixture, [event(15), event(10)])
    assert ids() == [(333, 444), (111, 222)]  # sequence changes, event identity stays the same
    save_events(session, fixture, [event(10, 555), event(15, 333, 777)])
    assert ids() == [(555, None), (333, 777)]  # never mix IDs from conflicting answers
    save_events(session, fixture, [event(10, 555, 222), event(10, 666, 333)])
    save_events(session, fixture, [event(10)])
    assert ids() == [(None, None)]  # an ambiguous event cannot inherit either pair


def test_keepers_of_a_shown_saves_ranking_are_shown(session):
    from app.models.standings import PlayerSeasonStat
    from app.services.name_ko import shown_players

    league, season, team = session.execute(text(
        "SELECT s.competition_id, s.season, s.team_id FROM player_season_stats s"
        " JOIN competitions c ON c.id = s.competition_id AND c.active"
        " WHERE s.position = 'Goalkeeper' AND s.competition_id IN (39, 140, 135, 78, 61, 2, 3,"
        " 848) LIMIT 1")).one()
    session.execute(insert(Player).values(id=NEW, name="T. Keeper", updated_at=NOW))
    session.execute(insert(PlayerSeasonStat).values(
        player_id=NEW, team_id=team, competition_id=league, season=season,
        position="Goalkeeper", appearances=1, saves=999, raw={}, synced_at=NOW))
    session.execute(insert(Player).values(id=NEW + 1, name="Z. Bench", updated_at=NOW))
    session.execute(insert(PlayerSeasonStat).values(  # 0 saves: not in the ranking
        player_id=NEW + 1, team_id=team, competition_id=league, season=season,
        position="Goalkeeper", appearances=0, saves=0, raw={}, synced_at=NOW))
    shown = shown_players(session)
    assert shown[NEW] == (1, "T. Keeper")
    assert NEW + 1 not in shown


# ------------------------------------------- coaches in the monthly round (2026-12-18)

COACH_MATCH = 990_200


def _coach_schema(session):
    """0035 inside the rolled-back transaction while the shared DB is still on 0034."""
    from app.models.lineup_records import CoachNameByName

    if session.scalar(text("SELECT to_regclass('coach_names_by_name')")) is None:
        session.execute(text("ALTER TABLE coach_names_ko"
                             " DROP CONSTRAINT ck_coach_names_ko_source_allowed"))
        session.execute(text("ALTER TABLE coach_names_ko ADD CONSTRAINT"
                             " ck_coach_names_ko_source_allowed"
                             " CHECK (source IN ('operator', 'wikidata', 'ai'))"))
        CoachNameByName.__table__.create(session.connection())


# Test competition and teams of the coach tests, made in the rolled-back transaction: the
# tests read no real fixtures, teams or coaches (Codex N7).
COACH_CUP, HOME, AWAY, THIRD = 990_900, 990_901, 990_902, 990_903


def _coach_world(session):
    from app.models.name_ko import PlayerNameBatch
    from app.models.reference import Competition, Team
    from app.seed.competitions import COMPETITIONS

    PlayerNameBatch.__table__.create(session.connection(), checkfirst=True)
    _coach_schema(session)
    for table in ("fixture_details", "team_coaches", "coach_names_by_name", "coach_names_ko"):
        session.execute(text(f"DELETE FROM {table}"))  # rolled back
    seed = COMPETITIONS[0]
    session.add(Competition(id=COACH_CUP, group_key=seed.group_key, type=seed.type,
                            name_en="Coach Cup", short_name="Coach Cup", sort_order=999,
                            active=True))
    session.add(Competition(id=COACH_CUP + 50, group_key=seed.group_key, type=seed.type,
                            name_en="Hidden Cup", short_name="Hidden Cup", sort_order=998,
                            active=False))
    session.add_all(Team(id=i, name_en=f"Team {i}") for i in (HOME, AWAY, THIRD))
    session.flush()


def _coach_match(session, fixture_id, kickoff, home_coach, away_coach, *, home=HOME,
                 away=AWAY, cup=COACH_CUP, starters=True, status="finished"):
    from app.models.fixture import Fixture
    from app.models.match_detail import FixtureDetail

    session.add(Fixture(
        id=fixture_id, competition_id=cup, season=2026, kickoff_at=kickoff,
        kickoff_date_kst=kickoff.date(), status=status,
        finish_type="normal" if status == "finished" else None,
        status_short_raw="FT", home_team_id=home, away_team_id=away, goals_home=1,
        goals_away=0, synced_at=kickoff))
    session.flush()
    session.add(FixtureDetail(
        fixture_id=fixture_id, players=[], fetched_at=kickoff, fetched_status="finished",
        lineups=[{"team": {"id": home, "name": f"FC {home}"}, "coach": home_coach,
                  "startXI": [{"player": {"id": 1, "name": "P1", "pos": "M"}}] * starters},
                 {"team": {"id": away, "name": f"FC {away}"}, "coach": away_coach,
                  "startXI": [{"player": {"id": 2, "name": "P2", "pos": "M"}}] * starters}]))
    session.flush()


def _shown(session, fixture_id):
    from app.models.fixture import Fixture
    from app.services.match_detail import coach_display, lineup_coaches

    fixture = session.get(Fixture, fixture_id)
    blocks = session.execute(text("SELECT lineups FROM fixture_details WHERE fixture_id = :f"),
                             {"f": fixture_id}).scalar_one()
    shown = coach_display(session, lineup_coaches(session, fixture, blocks))
    return [shown.get("home"), shown.get("away")]


def _coach_answer(names):
    import json as _json

    def answer(ids):
        return _json.dumps([{"id": i, "ko": names[i], "confidence": "high",
                             "known_usage": False, "note": ""} for i in ids])

    return answer


def _quiet_daily(monkeypatch):
    monkeypatch.setattr(job, "daily_targets", lambda s, asks: [])
    monkeypatch.setattr(job, "sync_player_profiles", lambda c, *, without_name_row: None)
    monkeypatch.setattr(job, "sync_player_names_wikidata", lambda c, w: None)
    assert job.DAILY_MONTHLY_USD == 2.0  # the fixed cap, on an empty ledger


def test_new_coaches_are_named_by_the_monthly_round_by_id_or_by_name(session, monkeypatch):
    from app.models.lineup_records import CoachNameByName, CoachNameKo
    from app.services.coach_names import (
        ConfirmedCoach,
        coach_name_by_name,
        save_ai_coach,
        save_confirmed,
        save_operator_by_name,
    )
    from app.services.name_ko import AiName

    _coach_world(session)
    _coach_match(session, COACH_MATCH, NOW,
                 {"id": 990011, "name": "Arne Newman"}, {"id": None, "name": "Vítor Matoss"})
    _coach_match(session, COACH_MATCH + 1, NOW - timedelta(days=30),
                 {"id": 990012, "name": "Kept Coach"}, {"id": 0, "name": "Known Byname"})
    save_confirmed(session, ConfirmedCoach(990012, "Kept Coach", "켑트 코치", "operator"), NOW)
    save_operator_by_name(session, "Known Byname", "노운 바이네임", NOW)
    session.flush()

    targets = job.coach_targets(session)
    assert [(t["id"] > 0, t["name"]) for t in targets] == [
        (True, "Arne Newman"), (False, "Vítor Matoss")]
    assert targets[0]["teams"] == [f"FC {HOME}"]

    _quiet_daily(monkeypatch)
    batches = FakeBatches(_coach_answer({990011: "아르네 뉴먼", -1: "비토르 마토스"}))
    ctx = JobContext(session=session, params={})
    job.sync_player_names_daily(ctx, batches, object(), _free_lock())
    request = batches.created[0][2][0]
    assert request.metadata["kind"] == "coach" and "감독 목록" in request.contents
    assert ctx.recorded["steps"]["ai"]["coaches"] == 2

    ctx = JobContext(session=session, params={})
    job.sync_player_names_daily(ctx, batches, object(), _free_lock())  # collected
    assert ctx.recorded["steps"]["collect"]["coaches_inserted"] == 2
    by_id = session.get(CoachNameKo, 990011)
    assert (by_id.name_ko, by_id.source) == ("아르네 뉴먼", "ai")
    assert coach_name_by_name(session, "vitor  MATOSS") == ("비토르 마토스", "ai")
    assert session.get(CoachNameByName, "vitor matoss").source == "ai"
    assert _shown(session, COACH_MATCH) == ["아르네 뉴먼", "비토르 마토스"]
    assert _shown(session, COACH_MATCH + 1) == ["켑트 코치", "노운 바이네임"]
    assert len(batches.created) == 1  # nothing left to ask
    assert job.coach_targets(session) == []

    # An AI name never replaces a row; the operator's name by name replaces the AI one.
    item = AiName(id=990011, ko="다른 이름", confidence="high", known_usage=False, note="")
    assert not save_ai_coach(session, 990011, "Arne Newman", item, job.DAILY_ROUND, NOW)
    assert not save_ai_coach(session, None, "Vitor Matoss", item, job.DAILY_ROUND, NOW)
    save_operator_by_name(session, "Vítor Matoss", "비토르 마투스", NOW)
    assert session.get(CoachNameByName, "vitor matoss").source == "operator"


def test_the_screen_and_the_targets_read_a_lineup_coach_the_same_way(session, monkeypatch):
    """Codex N4 (2026-12-18): decoded names, string ids and one-word names are judged alike by
    the match screen and the AI targets; a stored name is shown and not asked again."""
    _coach_world(session)
    _coach_match(session, COACH_MATCH, NOW,
                 {"id": None, "name": "Jos&eacute; Santos"}, {"id": "12", "name": "Dunga"})
    assert _shown(session, COACH_MATCH) == ["José Santos", "Dunga"]
    targets = job.coach_targets(session)
    assert sorted(t["name"] for t in targets) == ["Dunga", "José Santos"]
    assert all(t["id"] < 0 for t in targets)  # a string id is no id, on both sides

    _quiet_daily(monkeypatch)
    names = {t["id"]: ("호세 산투스" if t["name"] == "José Santos" else "둥가") for t in targets}
    batches = FakeBatches(_coach_answer(names))
    job.sync_player_names_daily(JobContext(session=session, params={}), batches, object(),
                                _free_lock())
    job.sync_player_names_daily(JobContext(session=session, params={}), batches, object(),
                                _free_lock())
    assert _shown(session, COACH_MATCH) == ["호세 산투스", "둥가"]
    assert job.coach_targets(session) == []

    # Each lineup is judged before names are merged: 'J. Smithe' resolved by a nearby lineup
    # in the latest match stays open in an older one of another team; a name in another
    # script keeps its key.
    from app.services.coach_names import ConfirmedCoach, save_confirmed

    _coach_match(session, COACH_MATCH + 2, NOW + timedelta(days=60),
                 {"id": None, "name": "J. Smithe"}, {"id": None, "name": "Иван Иванов"})
    _coach_match(session, COACH_MATCH + 3, NOW + timedelta(days=62),
                 {"id": 990013, "name": "John Smithe"}, {})
    save_confirmed(session, ConfirmedCoach(990013, "John Smithe", "존 스미스", "operator"), NOW)
    _coach_match(session, COACH_MATCH + 4, NOW - timedelta(days=200),
                 {"id": None, "name": "J. Smithe"}, {}, home=THIRD)
    session.flush()
    assert _shown(session, COACH_MATCH + 2) == ["존 스미스", "Иван Иванов"]
    assert {t["name"]: t["teams"] for t in job.coach_targets(session)} == {
        "Иван Иванов": [f"FC {AWAY}"], "J. Smithe": [f"FC {THIRD}"]}


def test_an_initial_or_a_part_of_a_name_that_fits_two_coaches_is_not_linked(session):
    """Codex N3 (2026-12-18)."""
    from app.services.coach_names import ConfirmedCoach, save_confirmed
    from app.services.match_detail import coach_id_by_name

    _coach_world(session)
    _coach_match(session, COACH_MATCH, NOW, {"id": None, "name": "J. Smith"}, {})
    _coach_match(session, COACH_MATCH + 1, NOW - timedelta(days=3),
                 {"id": 990021, "name": "James Smith"}, {})
    _coach_match(session, COACH_MATCH + 2, NOW + timedelta(days=5),
                 {"id": 990022, "name": "John Smith"}, {})
    save_confirmed(session, ConfirmedCoach(990021, "James Smith", "제임스 스미스", "operator"),
                   NOW)
    session.flush()
    assert _shown(session, COACH_MATCH) == ["J. Smith", None]  # two coaches fit
    session.execute(text("DELETE FROM fixture_details WHERE fixture_id = :f"),
                    {"f": COACH_MATCH + 2})
    session.flush()
    assert _shown(session, COACH_MATCH) == ["제임스 스미스", None]  # one coach of the team

    save_confirmed(session, ConfirmedCoach(990023, "Alex John Smith", "알렉스 존 스미스",
                                           "operator"), NOW)
    session.flush()
    assert coach_id_by_name(session, "Alex Peter Smith") is None  # middle names clash
    assert coach_id_by_name(session, "Alex Smith") == 990023
    assert coach_id_by_name(session, "A. Smith") is None  # an initial alone, no team

    # Two coaches of the team fit nearby: the lookup over all stored names, which knows only
    # the one with a Korean name, is not asked either (third review).
    _coach_match(session, COACH_MATCH + 5, NOW + timedelta(days=100),
                 {"id": None, "name": "Alex Smith"}, {})
    _coach_match(session, COACH_MATCH + 6, NOW + timedelta(days=98),
                 {"id": 990023, "name": "Alex Smith"}, {})
    _coach_match(session, COACH_MATCH + 7, NOW + timedelta(days=103),
                 {"id": 990024, "name": "Alex Smith"}, {})
    assert _shown(session, COACH_MATCH + 5) == ["Alex Smith", None]
    session.execute(text("DELETE FROM fixture_details WHERE fixture_id = :f"),
                    {"f": COACH_MATCH + 7})
    session.flush()
    assert _shown(session, COACH_MATCH + 5) == ["알렉스 존 스미스", None]


def test_only_coaches_a_screen_shows_are_asked(session):
    """Codex N4 (third review): no lineup without a starting XI, nor a match of an inactive
    competition; nor (its recommendation) one of a match whose page shows no lineups."""
    _coach_world(session)
    _coach_match(session, COACH_MATCH, NOW, {"id": 990031, "name": "Bench Only"},
                 {"id": None, "name": "Bench Byname"}, starters=False)
    _coach_match(session, COACH_MATCH + 1, NOW, {"id": 990032, "name": "Hidden Coach"},
                 {"id": None, "name": "Hidden Byname"}, cup=COACH_CUP + 50)
    for n, status in enumerate(("abandoned", "postponed", "cancelled")):
        _coach_match(session, COACH_MATCH + 10 + n, NOW, {"id": 990040 + n, "name": "Off Coach"},
                     {"id": None, "name": f"Off Byname {n}"}, status=status)
    assert job.coach_targets(session) == []
    _coach_match(session, COACH_MATCH + 2, NOW, {"id": 990033, "name": "Shown Coach"},
                 {"id": None, "name": "Shown Byname"})
    assert [t["name"] for t in job.coach_targets(session)] == ["Shown Coach", "Shown Byname"]


def test_coach_answers_are_checked_and_a_coach_backlog_is_left_out(session, monkeypatch):
    from app.services.coach_names import checked_coach_answers
    from app.services.name_ko import AiAnswer, AiName

    def item(i, ko):
        return AiName(id=i, ko=ko, confidence="low", known_usage=False, note="")

    odd = ["김 Smith", "김 2세", "김-감독", "김🙂", "김."]  # Codex N1
    answer = AiAnswer(players=[item(1, " 펩  과르디올라 "), item(2, "Pep"), item(3, None),
                               item(4, "가"), item(4, "나"), item(9, "남의 답"),
                               *[item(20 + n, ko) for n, ko in enumerate(odd)]])
    usable = checked_coach_answers([1, 2, 3, 4, *range(20, 20 + len(odd))], answer)
    assert {k: v.ko for k, v in usable.items()} == {1: "펩 과르디올라"}
    from app.services.coach_names import save_operator_by_name

    _coach_schema(session)
    for ko in odd[:5]:
        with pytest.raises(ValueError):
            save_operator_by_name(session, "John Smith", ko, NOW)

    _daily_players(session, monkeypatch, datetime.now(UTC))
    many = [{"id": 980_000 + i, "name": f"Coach {i}", "teams": []} for i in range(3)]
    monkeypatch.setattr(job, "coach_targets", lambda s: many)
    monkeypatch.setattr(job, "DAILY_MAX_COACHES", 2)
    monkeypatch.setattr(job, "sync_player_profiles", lambda c, *, without_name_row: None)
    monkeypatch.setattr(job, "sync_player_names_wikidata", lambda c, w: None)
    batches = FakeBatches(_answer)
    ctx = JobContext(session=session, params={})
    job.sync_player_names_daily(ctx, batches, object(), _free_lock())
    step = ctx.recorded["steps"]["ai"]
    assert (step["coaches"], step["coaches_waiting"]) == (2, 1)
    assert [r.metadata["kind"] for r in batches.created[0][2]] == ["player", "coach"]
