"""Coach name candidates (04 lineup stage 2): a shared name alone is never more than a candidate,
and only the rows the user marked are stored."""

import pytest

from app.coach_names import NAME_ONLY, Coach, Manager, candidate_rows, confirmed_rows, same_club


def manager(qid, label, name, **clubs):
    item = Manager(qid, label, {name}, "1970")
    for club, club_name in clubs.items():
        item.clubs[club].add(club_name)
    return item


def test_same_club_needs_every_telling_word():
    assert same_club("Brighton", ["Brighton & Hove Albion F.C."])
    assert same_club("Manchester United", ["Manchester United F.C."])
    assert not same_club("Manchester United", ["Manchester City F.C."])
    assert same_club("Leeds", ["Leeds United F.C."])
    assert same_club("Union St. Gilloise", ["Royale Union Saint-Gilloise"])
    assert not same_club("Barcelona", ["FC Barcelona B"])
    assert not same_club("Inter", ["AC Milan"])


def test_candidates_put_the_team_match_first_and_mark_the_rest():
    managers = {
        m.qid: m
        for m in (
            manager("Q1", "존 스미스", "John Smith", a="Leeds United F.C."),
            manager("Q2", "존 스미스", "John Smith", b="Arsenal F.C."),
            manager("Q3", "피터 존스", "Peter Jones", c="Arsenal F.C."),
        )
    }
    rows = list(
        candidate_rows([Coach(7, "John Smith", ["Arsenal"]), Coach(8, "Nobody Known")], managers)
    )
    assert [(r["coach_id"], r.get("위키데이터")) for r in rows] == [
        ("7", "Q2"),
        ("7", "Q1"),
        ("8", None),
    ]
    assert rows[0]["근거"] == "팀 일치: Arsenal F.C."
    assert rows[1]["근거"] == NAME_ONLY
    assert rows[1]["위키데이터 팀"] == "Leeds United F.C."
    assert rows[2]["근거"] == "후보 없음"
    assert all(r["확정"] == "" for r in rows)  # the tool confirms nothing itself


def test_a_one_word_name_needs_the_team_or_exactly_that_name():
    managers = {
        m.qid: m
        for m in (
            manager("Q1", "미첼", "Míchel", a="Getafe CF"),
            manager("Q2", "미셸 플라티니", "Michel Platini", b="France"),
            manager("Q3", "미셸 프뢰돔", "Michel Preud'homme", c="AFC Ajax"),
        )
    }
    rows = candidate_rows([Coach(82, "Míchel", ["Ajax"])], managers)
    assert [r["위키데이터"] for r in rows] == ["Q3", "Q1"]


def row(**values):
    return {
        "확정": "y",
        "coach_id": "7",
        "원문": "John Smith",
        "한글명": "존 스미스",
        "위키데이터 한글명": "존 스미스",
        "위키데이터": "Q2",
        "근거": "팀 일치: Arsenal F.C.",
        **values,
    }


def test_only_marked_rows_are_confirmed_and_the_users_spelling_is_the_operators():
    marked = confirmed_rows(
        [row(), row(확정="", coach_id="8"), row(coach_id="9", 한글명="존 스미쓰"),
         row(coach_id="10", 한글명=" 펩\u3000 과르디올라 ")]
    )
    assert [(c.coach_id, c.source, c.name_ko) for c in marked] == [
        (7, "wikidata", "존 스미스"),
        (9, "operator", "존 스미쓰"),
        (10, "operator", "펩 과르디올라"),  # spaces tidied as for AI and `name` (Codex N1)
    ]


@pytest.mark.parametrize(
    "rows",
    [[row(), row(위키데이터="Q1")], [row(한글명="")], [row(한글명="John")], [row(coach_id="0")],
     [row(한글명="김 Smith")], [row(한글명="김-감독")]],
)
def test_a_file_with_a_wrong_row_is_refused(rows):
    with pytest.raises(ValueError):
        confirmed_rows(rows)
