"""Korean names, step 1: profile parsing and the job's tier parameter (chat 01, ⑥)."""

import json
from contextlib import nullcontext
from datetime import date
from unittest.mock import MagicMock, Mock

import pytest
from sqlalchemy.engine import ScalarResult
from sqlalchemy.orm import Session

from app.services.match_detail import _event_rows
from app.services.name_ko import parse_profile
from app.services.standings import IncompleteData
from app.sync.name_ko import _tiers


def test_profile_gives_the_full_name_and_birth_date():
    answer = [{"player": {
        "id": 7, "name": "A. Jashari", "firstname": "Ardon", "lastname": "Jashari",
        "birth": {"date": "2002-07-30"}, "nationality": "Switzerland",
        "photo": "https://media.api-sports.io/football/players/7.png",
    }}]
    profile = parse_profile(answer, 7)
    assert profile["firstname"] == "Ardon" and profile["lastname"] == "Jashari"
    assert profile["birth_date"] == date(2002, 7, 30)
    assert profile["nationality"] == "Switzerland"


def test_profile_blanks_and_bad_dates_are_missing_values():
    profile = parse_profile([{"player": {
        "id": 7, "name": " ", "firstname": "", "birth": {"date": "30/07/2002"},
    }}], 7)
    assert profile["name"] is None and profile["firstname"] is None
    assert profile["birth_date"] is None


def test_no_profile_is_an_answer_and_another_player_is_not():
    assert parse_profile([], 7) is None
    with pytest.raises(IncompleteData):
        parse_profile([{"player": {"id": 8, "name": "Other"}}], 7)
    with pytest.raises(IncompleteData):
        parse_profile(None, 7)


def test_tier_parameter():
    assert _tiers(None) == (1, 2, 3)
    assert _tiers("1") == (1,)
    assert _tiers("2,3") == (2, 3)
    with pytest.raises(ValueError):
        _tiers("4")


def test_the_daily_run_makes_no_paid_requests_when_all_shown_players_have_name_rows(monkeypatch):
    from app.services import name_ko as service
    from app.sync import name_ko as job
    from app.sync.registry import JobContext

    monkeypatch.setattr(service, "shown_players", lambda session: {7: (1, "P. Example")})
    monkeypatch.setattr(job, "coach_targets", lambda session: [])  # all coaches named
    session = MagicMock(spec=Session)
    empty = MagicMock(spec=ScalarResult)
    empty.all.return_value = []

    def scalars(statement, params=None):
        if "SELECT player_id FROM player_names WHERE player_id" in str(statement):
            assert params == {"ids": [7]}
            return [7]
        return empty

    def execute(statement, params=None):
        if "SELECT id, firstname, birth_date, profile_checked_at" in str(statement):
            return [(7, None, None, None)]  # The manual profile job would ask for this player.
        return []

    session.scalars.side_effect = scalars
    session.execute.side_effect = execute
    session.scalar.return_value = 0
    assert [target.player_id for target in service.profile_targets(session)] == [7]
    api_football = Mock(side_effect=AssertionError("unnecessary profile lookup"))
    monkeypatch.setattr(JobContext, "api_football", api_football)
    batches = Mock()
    batches.jobs.return_value = []
    wikimedia = Mock(requests=0)
    ctx = JobContext(session=session, params={})

    job.sync_player_names_daily(ctx, batches, wikimedia, lambda name: nullcontext(True))

    assert ctx.recorded["steps"]["profiles"] == {"targets": 0, "saved": 0}
    assert ctx.recorded["steps"]["ai"]["players"] == 0
    api_football.assert_not_called()
    batches.create.assert_not_called()


def test_events_keep_the_provider_player_ids():
    rows = _event_rows(1, [
        {"time": {"elapsed": 10}, "team": {"id": 50}, "type": "Goal", "detail": "Normal Goal",
         "player": {"id": 7, "name": "A. Jashari"}, "assist": {"id": None, "name": None}},
        {"time": {"elapsed": 20}, "team": {"id": 50}, "type": "subst", "detail": "Sub 1",
         "player": {"id": "9", "name": "B"}, "assist": {"id": 11, "name": "C"}},
    ])
    assert (rows[0]["player_id"], rows[0]["assist_id"]) == (7, None)
    assert (rows[1]["player_id"], rows[1]["assist_id"]) == (None, 11)  # only integer ids


def test_korean_label_drops_notes_and_refuses_other_scripts():
    from app.services.name_ko import korean_label

    assert korean_label("김민재 (축구 선수)") == "김민재"
    assert korean_label("Kim Min-jae") is None
    assert korean_label(None) is None


def test_labels_that_may_not_be_the_shown_name_wait_for_review():
    from app.services.name_ko import label_status

    assert label_status("E. Haaland", "엘링 홀란") == "checked"
    assert label_status("Bruno Fernandes", "브루누 페르난드스") == "checked"
    assert label_status("Raphinha", "하파에우 지아스 벨롤리") == "needs_review"  # legal name
    assert label_status("Rodri", "로드리") == "checked"
    assert label_status("M. de Ligt", "마테이스 더 리흐트 판") == "needs_review"  # 4 words
    assert label_status("K. Mitoma", "미토마 Kaoru") == "needs_review"


def test_a_server_error_is_asked_once_more_and_a_refusal_is_not(monkeypatch):
    from app.services.player_photos import WikimediaError
    from app.sync import name_ko as job

    monkeypatch.setattr(job, "SERVER_ERROR_PAUSE", 0)
    answers = [WikimediaError("query.wikidata.org: HTTP 502"), "ok"]

    def flaky(_):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert job._ask(flaky, None) == "ok"

    def refused(_):
        raise WikimediaError("query.wikidata.org: HTTP 429")

    with pytest.raises(WikimediaError):
        job._ask(refused, None)


def test_ai_answers_are_checked_before_they_are_stored():
    from app.services.name_ko import AiAnswer, checked_answers

    answer = AiAnswer.model_validate({"players": [
        {"id": 1, "ko": " 페레  미야 ", "confidence": "high", "known_usage": True, "note": ""},
        {"id": 2, "ko": "Pere", "confidence": "high", "known_usage": False, "note": ""},
        {"id": 3, "ko": None, "confidence": "low", "known_usage": False, "note": "이니셜"},
        {"id": 4, "ko": "가", "confidence": "high", "known_usage": False, "note": ""},
        {"id": 4, "ko": "나", "confidence": "high", "known_usage": False, "note": ""},
        {"id": 6, "ko": "가" * 26, "confidence": "high", "known_usage": False, "note": ""},
        {"id": 7, "ko": "가 나 다 라 마 바", "confidence": "high", "known_usage": False,
         "note": ""},
        {"id": 9, "ko": "다", "confidence": "high", "known_usage": False, "note": ""},
    ]})
    usable = checked_answers([1, 2, 3, 4, 5, 6, 7], answer)
    assert usable[1].ko == "페레 미야"
    # Latin, no name (asked again since Codex 2026-12-12), twice answered, too long, too many
    # words, not asked, unanswered: left out
    assert set(usable) == {1}


def test_ai_answers_are_strictly_typed_and_read_in_both_shapes():
    from pydantic import ValidationError

    from app.services.name_ko import parse_ai_text

    item = {"id": 1, "ko": "가", "confidence": "high", "known_usage": False, "note": ""}
    assert parse_ai_text(json.dumps([item])).players[0].id == 1  # bare list (batch test)
    assert parse_ai_text(json.dumps({"players": [item]})).players[0].ko == "가"
    for bad in ({**item, "id": "1"}, {**item, "known_usage": "true"}, {**item, "extra": 1}):
        with pytest.raises(ValidationError):
            parse_ai_text(json.dumps([bad]))


def test_only_confident_ai_names_that_keep_the_rules_skip_the_review():
    from app.services.name_ko import AiName, ai_status, keep_rules

    def item(ko, confidence="high"):
        return AiName(id=1, ko=ko, confidence=confidence, known_usage=False, note="")

    assert ai_status(item("피오트르 파르델")) == "generated"
    assert ai_status(item("케이넌 데이비스", "medium")) == "needs_review"
    assert keep_rules(item("피오트르 파르델"), "P. Pardel", "Piotr").ko == "피오트르 파르델"
    assert keep_rules(item("페드라사"), "Pedraza").ko == "페드라사"
    # a one-word registered name answered with the full name (rule 3): refused, never shown
    assert keep_rules(item("알폰소 페드라사"), "Pedraza") is None
    assert keep_rules(item("알폰소페드라사"), "Pedraza") is None


def test_ai_cost_is_the_batch_price_with_thinking_as_output():
    from app.services.name_ko import ai_cost

    assert ai_cost({"input": 1_000_000, "output": 0, "thoughts": 0}) == 1.5
    # the batch test of 2026-12-12 (A): $0.0382
    assert ai_cost({"input": 3266, "output": 1515, "thoughts": 2930}) == pytest.approx(
        0.0382, abs=1e-4)


def test_the_reserve_bounds_input_by_bytes_and_output_by_the_cap():
    from app.sync.name_ko import MAX_OUTPUT_TOKENS, SCHEMA_BYTES, ai_prompt, request_bounds

    chunk = [{"id": i, "name": f"P. Player{i}", "firstname": "Piotr", "lastname": "Player",
              "nationality": "Poland", "birth_date": "2000-01-01"} for i in range(50)]
    expected, reserved = request_bounds(chunk)
    floor = (len(ai_prompt(chunk).encode()) + 2 * SCHEMA_BYTES) * 1.5 / 1_000_000
    assert 0 < expected < reserved
    assert reserved >= floor + MAX_OUTPUT_TOKENS * 7.5 / 1_000_000


def test_the_budget_takes_only_a_positive_number():
    from app.sync.name_ko import _budget

    assert _budget("3.8") == 3.8
    for bad in (None, "", "nan", "inf", "-1", "0", "abc"):
        with pytest.raises(ValueError):
            _budget(bad)


def test_unknown_top_level_fields_are_refused():
    from pydantic import ValidationError

    from app.services.name_ko import parse_ai_text

    with pytest.raises(ValidationError):
        parse_ai_text(json.dumps({"players": [], "extra": 1}))


def test_team_answers_keep_hangul_numbers_and_acronyms_only():
    from app.services.name_ko import TeamAnswer, checked_team_answers, team_status

    def item(i, ko, confidence="high"):
        return {"id": i, "ko": ko, "confidence": confidence, "known_usage": False, "note": ""}

    answer = TeamAnswer.model_validate({"teams": [
        item(1, "샬케 04"), item(2, "AEK 아테네"), item(3, "레알 마드리드 U21"),
        item(4, "Schalke"), item(5, "AEK"), item(6, "가" * 31), item(7, None, "low"),
        item(8, "왓퍼드", "medium"),
    ]})
    usable = checked_team_answers(range(1, 9), answer)
    # Latin words, an acronym alone (no Hangul), too long: left out
    assert set(usable) == {1, 2, 3, 7, 8}
    assert team_status(usable[1]) == ("ai", "generated")
    assert team_status(usable[8]) == ("ai", "needs_review")
    assert team_status(usable[7]) == ("none", "needs_review")


def test_initials_are_read_as_given_never_expanded():
    from app.services.name_ko import AiName, initials_kept, keep_rules

    assert initials_kept("J. Smith", "제이 스미스")
    assert initials_kept("J. P. Moore", "제이 피 무어")
    assert not initials_kept("J. Smith", "존 스미스")  # an invented first name
    assert not initials_kept("J. Smith", "제이")  # the surname dropped
    assert initials_kept("Erling Haaland", "엘링 홀란")  # no initials: nothing to check

    def item(ko):
        return AiName(id=1, ko=ko, confidence="high", known_usage=False, note="")

    assert keep_rules(item("제이 스미스"), "J. Smith").ko == "제이 스미스"
    corrected = keep_rules(item("존 스미스"), "J. Smith")
    assert (corrected.ko, corrected.confidence) == ("제이 스미스", "low")
    assert keep_rules(item("스미스"), "J. Smith") is None  # nothing to read as given
    assert keep_rules(item("존 앨런 스미스"), "J. Smith") is None  # invented middle name
    assert keep_rules(item("제이 앨런 스미스"), "J. Smith") is None
    assert keep_rules(item("윌 " + "가" * 23), "W. Smith") is None  # expansion exceeds limit
    assert keep_rules(item("존 판데이크"), "J. van Dijk").ko == "제이 판데이크"
    assert keep_rules(item("존 스미스"), "J. Smith", "John").ko == "존 스미스"  # profile name


def test_wikidata_cannot_display_an_expanded_registered_name(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from app.services.name_ko import save_wikidata_name

    session = Mock()
    now = Mock()
    assert not save_wikidata_name(session, 7, "Pedraza", "Q7", "알폰소 페드라사", now)
    assert not save_wikidata_name(session, 7, "J. Smith", "Q7", "존 앨런 스미스", now)
    session.execute.assert_not_called()
    session.execute.return_value = SimpleNamespace(first=lambda: (7,))
    assert save_wikidata_name(session, 7, "J. Smith", "Q7", "존 스미스", now)
    sql = session.execute.call_args.args[0].compile().params
    assert (sql["name_ko"], sql["status"]) == ("제이 스미스", "needs_review")


def test_hyphenated_surnames_and_long_names_read_as_they_are_are_kept():
    from app.services.name_ko import AiName, keep_rules

    def item(ko):
        return AiName(id=1, ko=ko, confidence="high", known_usage=False, note="")

    # a hyphenated surname written as two words (22 stored names, 2026-12-12)
    assert keep_rules(item("비 스펜서 애덤스"), "B. Spencer-Adams").ko == "비 스펜서 애덤스"
    assert keep_rules(item("비 스펜서 애덤스 존"), "B. Spencer-Adams") is None  # one too many
    # a long one-word name read as it is, not the full name run together
    assert keep_rules(item("스토이치코프"), "Stoichkov", "Juan Diego").ko == "스토이치코프"
    assert keep_rules(item("오로비오고이코에체아"), "Orobiogoikoetxea").ko == "오로비오고이코에체아"
    assert keep_rules(item("알폰소페드라사"), "Pedraza") is None


def test_the_monthly_round_sends_what_the_budget_allows():
    from app.sync.name_ko import parts_reserve, within_budget

    def part(kind, start):
        people = [{"id": start + i, "name": f"Player {i}", "teams": []} for i in range(3)]
        return kind, people

    parts = [part("player", 0), part("player", 10), part("player", 20)]
    one, two = parts_reserve(parts[:1]), parts_reserve(parts[:2])
    assert within_budget(parts, 100.0) == parts
    assert within_budget(parts, two + 0.001) == parts[:2]
    assert within_budget(parts, one - 0.001) == []
    assert within_budget(parts, -1.0) == []
    assert within_budget([], 1.0) == []


def test_a_name_left_without_an_answer_is_asked_a_few_times_only():
    from app.sync.name_ko import MAX_ASKS, coach_key, split_unanswered, times_asked

    class Ledger:
        def scalars(self, _):
            return [
                [{"ids": [1, 2]}, {"kind": "team", "ids": [1], "names": {"1": "Team"}}],
                [{"kind": "player", "ids": [2]},
                 {"kind": "coach", "ids": [7, -1], "names": {"7": "J. Smith", "-1": "Rená Wag"}}],
                None,
            ]

    asks = times_asked(Ledger())
    assert (asks["player", 1], asks["player", 2], asks["player", 3]) == (1, 2, 0)
    # A coach counts by id; another one of the same spelling was never asked.
    assert asks[coach_key(7, "J. Smith")] == 1 and asks[coach_key(8, "J. Smith")] == 0
    # By name when there is no id, whatever the local number was.
    assert asks[coach_key(-5, "Rena Wag")] == 1
    people = [{"id": n} for n in range(MAX_ASKS + 1)]
    send, stuck = split_unanswered(people, lambda p: p["id"])
    assert [p["id"] for p in send] == list(range(MAX_ASKS))
    assert [p["id"] for p in stuck] == [MAX_ASKS]
