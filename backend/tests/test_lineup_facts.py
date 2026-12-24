"""Participation, events and match numbers of lineup players (04 lineup stage 2)."""

from types import SimpleNamespace

from app.services.lineup_facts import shown_events, with_match_facts
from app.services.match_detail import _lineups
from app.services.provider_corrections import corrected_goals

HOME, AWAY = 10, 20


def fixture(status="finished", finish="normal"):
    return SimpleNamespace(
        id=1, status=status, finish_type=finish, home_team_id=HOME, away_team_id=AWAY
    )


def event(seq, kind, player, assist=None, at=50, extra=None, team=HOME, detail=None, comments=None):
    return SimpleNamespace(
        seq=seq,
        fixture_id=1,
        type=kind,
        player_id=player,
        assist_id=assist,
        elapsed=at,
        extra=extra,
        team_id=team,
        detail=detail,
        comments=comments,
    )


def sub(seq, off, on, at=60, **kwargs):
    return event(seq, "subst", off, on, at, **kwargs)


def stats(player, minutes=None, rating=None, goals=None, assists=None, yellow=None, captain=False):
    return {
        "player": {"id": player},
        "statistics": [
            {
                "games": {"minutes": minutes, "rating": rating, "captain": captain},
                "goals": {"total": goals, "assists": assists},
                "cards": {"yellow": yellow, "red": None},
            }
        ],
    }


def facts(events=(), players=None, *, match=None, final=True, starters=(1, 2), bench=(11, 12, 13)):
    match = match or fixture()
    # The starters' rows unless given otherwise: the provider gave the team's statistics.
    players = [stats(1, 90), stats(2, 90)] if players is None else players
    [home] = _lineups(
        match,
        [
            {
                "team": {"id": HOME},
                "formation": "4-3-3",
                "startXI": [{"player": {"id": i, "name": f"S{i}", "pos": "M"}} for i in starters],
                "substitutes": [
                    {"player": {"id": i, "name": f"B{n}", "pos": "M"}} for n, i in enumerate(bench)
                ],
            }
        ],
    )
    filled = with_match_facts(
        match, home, [{"team": {"id": HOME}, "players": list(players)}], list(events), final=final
    )
    return [*filled.start_xi, *filled.substitutes]


def states(*args, **kwargs):
    return [p.participation for p in facts(*args, **kwargs)]


def listed(player):
    return [(e.kind, e.elapsed, e.extra) for e in player.events]


def test_the_four_states_of_a_substitute():
    events = [sub(0, 1, 11)]
    played = [stats(1, 60), stats(2, 90)]
    players = [*played, stats(11, 30, "6.9"), stats(12, 0), stats(13)]
    assert states(events, players) == ["starter", "starter", "played", "unused", "unused"]
    # No row of his own beside the team's others is as good as 0 minutes ...
    assert states(events)[2:] == ["played", "unused", "unused"]
    # ... but without any statistics of the team a missing substitution would not show.
    assert states(events, [])[2:] == ["played", "unknown", "unknown"]
    # Nor would it with a part of them: an empty row, or a starter's missing (Codex N22).
    assert states(events, [{"player": {"id": 1}, "statistics": []}])[3:] == ["unknown"] * 2
    assert states(events, [played[0]])[3:] == ["unknown"] * 2
    assert states(events, [played[0], stats(2)])[3:] == ["unknown"] * 2
    # A starter filed under another id, or 0 (fixtures 1635731, 1575253), is still there.
    assert states(events, [played[0], stats(99, 90)])[3:] == ["unused"] * 2
    assert states(events, [played[0], stats(0, 90)])[3:] == ["unused"] * 2
    assert states(events, match=fixture("live", None))[2:] == ["played", "waiting", "waiting"]
    assert states((), match=fixture("scheduled", None)) == ["not_started"] * 5


def test_absence_proves_nothing_without_a_complete_record():
    one = [sub(0, 1, 11)]
    assert states(())[2:] == ["unknown"] * 3  # no substitution event of the team
    assert states([sub(0, 5, 6, team=AWAY)])[2:] == ["unknown"] * 3
    assert states([*one, sub(1, 2, None)])[2:] == ["played", "unknown", "unknown"]
    assert states([*one, sub(1, None, 12)])[2:] == ["played", "played", "unknown"]
    assert states([*one, sub(1, 8, 9, team=None)])[2:] == ["played", "unknown", "unknown"]
    # The other team's gap does not matter.
    assert states([*one, sub(1, 8, None, team=AWAY)])[2:] == ["played", "unused", "unused"]
    # A substitute played without an event: the team's events are incomplete.
    starters = [stats(1, 60), stats(2, 90)]
    assert states(one, [*starters, stats(12, 20)])[2:] == ["played", "played", "unknown"]
    # Not a normal finish, or a record read before the final whistle.
    assert states(one, match=fixture(finish="awarded"))[2:] == ["played", "unknown", "unknown"]
    assert states(one, final=False)[2:] == ["played", "unknown", "unknown"]
    # A player without an id (the provider's 0 included) can never be told.
    players = facts(one, bench=(11, 0, None))
    assert [(p.player_id, p.participation) for p in players[2:]] == [
        (11, "played"),
        (None, "unknown"),
        (None, "unknown"),
    ]


def test_a_substitute_who_did_something_played_even_without_his_substitution():
    one = [sub(0, 1, 11)]
    scored = [*one, event(1, "Goal", 12, detail="Normal Goal")]
    made = [*one, event(1, "Goal", 2, 12, detail="Normal Goal")]
    own = [*one, event(1, "Goal", 12, detail="Own Goal")]
    off = [*one, sub(1, 12, 2)]
    for events in (scored, made, own, off):
        # His substitution is missing, so the third one's absence proves nothing.
        assert states(events)[2:] == ["played", "played", "unknown"]
        assert states(events, match=fixture("live", None))[2:] == ["played", "played", "waiting"]
    # Added-time substitutes: 0 minutes and a rating (fixture 1636252).
    starters = [stats(1, 60), stats(2, 90)]
    assert states(one, [*starters, stats(13, 0, "6.5")])[2:] == ["played", "unknown", "played"]
    # A card is also shown to the bench.
    booked = [*one, event(1, "Card", 12, detail="Yellow Card")]
    assert states(booked)[2:] == ["played", "unused", "unused"]
    assert states(booked, match=fixture("live", None))[3] == "waiting"
    # Nothing is made up about when he came on.
    assert listed(facts(scored)[3]) == [("goal", 50, None)]


def test_a_goal_next_to_a_cancelled_one_of_the_same_player_counts():
    # 1570371: scored 6', another one cancelled 8'; 1570473: cancelled 90+8', then a penalty
    # filed at 90'. Score and statistics count both goals.
    first = [
        event(0, "Goal", 1, 2, 6, detail="Normal Goal"),
        event(1, "Var", 1, None, 8, detail="Goal cancelled"),
    ]
    scorer, maker, *_ = facts(first)
    assert (scorer.stats.goals, maker.stats.assists) == (1, 1)
    second = [
        event(18, "Var", 1, None, 90, 8, detail="Goal cancelled"),
        event(23, "Goal", 1, None, 90, detail="Penalty"),
    ]
    assert facts(second)[0].stats.goals == 1


def test_a_player_may_go_off_and_come_on_again():
    # Fixture 1570410: 20520 off 25' and on 81', 46887 off 25' and on 74'.
    events = [
        sub(0, 20520, 11, 25),
        sub(1, 46887, 12, 25),
        sub(2, 12, 46887, 74),
        sub(3, 11, 20520, 81, extra=None),
    ]
    rows = [stats(20520, 69), stats(46887, 41)]
    first, second, a, b, c = facts(events, rows, starters=(20520, 46887))
    assert listed(first) == [("sub_out", 25, None), ("sub_in", 81, None)]
    assert listed(second) == [("sub_out", 25, None), ("sub_in", 74, None)]
    assert listed(a) == [("sub_in", 25, None), ("sub_out", 81, None)]
    assert (first.participation, a.participation, b.participation, c.participation) == (
        "starter",
        "played",
        "played",
        "unused",
    )


def test_events_are_in_order_and_follow_the_timeline_rules():
    events = [
        sub(0, 1, 11, None),
        event(1, "Goal", 2, 1, 45, 2, detail="Normal Goal"),
        sub(2, 2, 12, 45),
        event(3, "Goal", 1, None, 20, detail="Penalty"),
        event(4, "Goal", 1, None, 30, detail="Own Goal"),
        event(5, "Goal", 1, None, 35, detail="Missed Penalty"),
        event(6, "Var", 1, None, 36, detail="Goal cancelled"),
        event(7, "Goal", 1, None, 120, 3, detail="Penalty", comments="Penalty Shootout"),
        event(8, "Card", 1, None, 40, detail="Yellow Card"),
        event(9, "Card", 1, None, 41, detail="Second Yellow card"),
        event(10, "Card", 2, None, 42),
    ]
    one, two, *_ = facts(events)
    assert listed(one) == [
        ("goal", 20, None),
        ("own_goal", 30, None),
        ("yellow", 40, None),
        ("red", 41, None),
        ("assist", 45, 2),
        ("sub_out", None, None),
    ]
    # Filed at 45' after a 45+2' goal: the provider's order within the minute is kept.
    assert listed(two) == [("goal", 45, 2), ("sub_out", 45, None)]
    # The own goal, the missed and cancelled ones and the shootout are no goals.
    assert (one.stats.goals, one.stats.yellow_cards, one.stats.red_cards) == (1, 1, 1)


def test_numbers_are_never_invented():
    goal = event(0, "Goal", 1, 2, 10, detail="Normal Goal")
    # Statistics of a player who played: an empty count is 0.
    one = facts([goal], [stats(1, 90, "7.1", goals=1, captain=True)])[0].stats
    assert (one.minutes, one.rating, one.goals, one.assists, one.yellow_cards) == (90, 7.1, 1, 0, 0)
    assert one.captain
    # No statistics: only what an event confirms.
    scorer, maker, bench, *_ = facts([goal], [])
    assert scorer.stats.model_dump(by_alias=False, exclude={"captain"}) == {
        "minutes": None,
        "rating": None,
        "goals": 1,
        "assists": None,
        "yellow_cards": None,
        "red_cards": None,
    }
    assert (maker.stats.goals, maker.stats.assists) == (None, 1)
    assert bench.stats.goals is None
    # A 0-minute row says nothing about the player's numbers.
    assert facts([goal], [stats(11, 0, "0")])[2].stats.goals is None
    # Live: the events are newer than the statistics.
    live = facts([goal], [stats(1, 8, None)], match=fixture("live", None))[0].stats
    assert (live.minutes, live.goals) == (8, 1)


# ---- goals that never counted (shown_events, 2026-12-20) --------------------------------


def goal(seq, player=None, name=None, at=50, team=HOME, detail="Normal Goal", comments=None):
    row = event(seq, "Goal", player, at=at, team=team, detail=detail, comments=comments)
    row.player_name = name
    return row


def scored(home, away, status="finished", finish="normal"):
    match = fixture(status, finish)
    match.goals_home, match.goals_away = home, away
    return match


def shown(match, *events):
    return [e.seq for e in shown_events(match, events)]


def taken_back(seq, at=50, team=HOME, extra=None):
    return event(seq, "Var", 9, at=at, extra=extra, team=team, detail="Penalty cancelled")


def test_unnamed_surplus_goal_by_a_cancelled_penalty_is_hidden():
    # 1570476: a penalty taken back at 4', then a goal at 5' that names nobody.
    events = (taken_back(0, 4), goal(1, at=5), goal(2, 7, "Gavi"), goal(3, 8, "S", team=AWAY))
    assert shown(scored(1, 1), *events) == [0, 2, 3]
    # 1635728: the cancelled penalty may also follow the goal.
    assert shown(scored(0, 0), goal(1, at=81), taken_back(2, 82)) == [2]


def test_a_goal_filed_without_its_added_time_after_the_cancelled_penalty_is_hidden():
    # 1552744 (3-2): cancelled at 90+13', then a goal at 90' that names nobody.
    events = (
        goal(0, 7, "M", at=30, team=AWAY), goal(1, 7, "M", at=54, team=AWAY),
        taken_back(2, 90, AWAY, extra=13), goal(3, 8, "L", at=90), goal(4, at=90, team=AWAY),
    )
    assert shown(scored(1, 2), *events) == [0, 1, 2, 3]
    assert shown(scored(1, 3), *events) == [0, 1, 2, 3, 4]  # the score has it
    # Another minute, or its own added time: no proof.
    assert shown(scored(0, 0), taken_back(0, 90, extra=4), goal(1, at=88)) == [0, 1]
    late = goal(1, at=90)
    late.extra = 9
    assert shown(scored(0, 0), taken_back(0, 90, extra=4), late) == [0, 1]
    assert shown(scored(0, 0), taken_back(0, 45, extra=4), goal(1, at=90)) == [0, 1]


def test_unnamed_goal_that_may_have_counted_stays():
    # The score has it.
    assert shown(scored(2, 0), taken_back(0), goal(1), goal(2, 7, "Gavi")) == [0, 1, 2]
    # Surplus, but nothing says this one was taken back: a later-cancelled named goal.
    cancelled = event(3, "Var", 7, at=70, detail="Goal cancelled")
    assert shown(scored(1, 0), goal(1, at=20), goal(2, 7, "Gavi", at=70), cancelled) == [1, 2, 3]
    # The cancelled penalty is the other side's, or two minutes away.
    assert shown(scored(0, 0), taken_back(0, team=AWAY), goal(1)) == [0, 1]
    assert shown(scored(0, 0), taken_back(0, 48), goal(1, at=50)) == [0, 1]
    # Filed before the added-time cancellation: a goal of the 90th minute.
    assert shown(scored(0, 0), goal(0, at=90), taken_back(1, 90, extra=4)) == [0, 1]
    # 45+5' and 50' are five added minutes and a half-time apart.
    assert shown(scored(0, 0), taken_back(0, 45, extra=5), goal(1, at=50)) == [0, 1]
    # One surplus, two by the cancelled penalty: which one counted is unknown.
    assert shown(scored(1, 0), taken_back(0), goal(1), goal(2)) == [0, 1, 2]
    # Missed penalties and shootout kicks are no goals, so nothing is surplus.
    missed = goal(2, 7, "Gavi", detail="Missed Penalty")
    kick = goal(3, 8, "Raphinha", comments="Penalty Shootout")
    assert shown(scored(1, 0), taken_back(0), goal(1), missed, kick) == [0, 1, 2, 3]


def test_named_goals_and_matches_without_a_normal_time_score_are_left_alone():
    var = taken_back(0)
    assert shown(scored(0, 0), var, goal(1, 7, "Bouaddi")) == [0, 1]
    assert shown(scored(0, 0), var, goal(1, name="Bouaddi")) == [0, 1]
    assert shown(scored(0, 0, status="live", finish=None), var, goal(1)) == [0, 1]
    # Extra-time goals may be missing from the stored score (1485260).
    for finish in ("aet", "pen", "awarded"):
        assert shown(scored(0, 0, finish=finish), var, goal(1)) == [0, 1]
    assert shown(scored(None, None), var, goal(1)) == [0, 1]


def test_goal_corrected_by_hand_only_as_the_provider_gives_it():
    # 1589422: an unnamed 90' goal of the away side nobody scored.
    def vikingur(name=None, at=90):
        row = goal(3, name=name, at=at, team=278)
        row.fixture_id = 1589422
        return row

    match = scored(2, 0)
    match.home_team_id, match.away_team_id = 563, 278
    assert shown(match, vikingur()) == []
    assert shown(match, vikingur(name="Someone")) == [3]
    assert shown(match, vikingur(at=89)) == [3]
    match.goals_away = 1
    assert shown(match, vikingur()) == [3]


def test_score_corrected_by_hand_only_as_the_provider_gives_it():
    assert corrected_goals(1485260, 0, 0) == (1, 1)
    assert corrected_goals(1485260, 1, 1) == (1, 1)
    assert corrected_goals(1485260, None, None) == (None, None)
    assert corrected_goals(1, 0, 0) == (0, 0)
