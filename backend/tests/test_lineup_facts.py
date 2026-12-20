"""Participation, events and match numbers of lineup players (04 lineup stage 2)."""

from types import SimpleNamespace

from app.services.lineup_facts import shown_events, with_match_facts
from app.services.match_detail import _lineups

HOME, AWAY = 10, 20


def fixture(status="finished", finish="normal"):
    return SimpleNamespace(
        id=1, status=status, finish_type=finish, home_team_id=HOME, away_team_id=AWAY
    )


def event(seq, kind, player, assist=None, at=50, extra=None, team=HOME, detail=None, comments=None):
    return SimpleNamespace(
        seq=seq,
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


def facts(events=(), players=(), *, match=None, final=True, starters=(1, 2), bench=(11, 12, 13)):
    match = match or fixture()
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
    players = [stats(11, 30, "6.9"), stats(12, 0), stats(13)]
    assert states(events, players) == ["starter", "starter", "played", "unused", "unused"]
    # No statistics row at all is as good as 0 minutes.
    assert states(events)[2:] == ["played", "unused", "unused"]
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
    assert states(one, [stats(12, 20)])[2:] == ["played", "played", "unknown"]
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
    assert states(one, [stats(13, 0, "6.5")])[2:] == ["played", "unknown", "played"]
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
    first, second, a, b, c = facts(events, starters=(20520, 46887))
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
    scorer, maker, bench, *_ = facts([goal])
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


def test_unnamed_surplus_goal_is_hidden_on_its_side_only():
    # 1570476: a penalty taken back at 4', then a goal at 5' that names nobody.
    var = event(0, "Var", 9, at=4, detail="Penalty cancelled")
    events = (var, goal(1, at=5), goal(2, 7, "Gavi"), goal(3, 8, "Swedberg", team=AWAY))
    assert shown(scored(1, 1), *events) == [0, 2, 3]
    # The other side's unnamed goal counts when that side's score has it.
    assert shown(scored(1, 1), goal(1), goal(2, 7, "Gavi"), goal(3, team=AWAY)) == [2, 3]


def test_unnamed_goal_stays_when_it_may_have_counted():
    assert shown(scored(2, 0), goal(1), goal(2, 7, "Gavi")) == [1, 2]
    # One surplus, two unnamed: which one counted is unknown.
    assert shown(scored(1, 0), goal(1), goal(2)) == [1, 2]
    # A missed penalty and shootout kicks are no goals, so nothing is surplus.
    assert shown(
        scored(1, 0, finish="pen"),
        goal(1),
        goal(2, 7, "Gavi", detail="Missed Penalty"),
        goal(3, 8, "Raphinha", comments="Penalty Shootout"),
    ) == [1, 2, 3]


def test_named_surplus_goal_live_and_awarded_matches_are_left_alone():
    assert shown(scored(0, 0), goal(1, 7, "Bouaddi")) == [1]
    assert shown(scored(0, 0), goal(1, name="Bouaddi")) == [1]
    assert shown(scored(0, 0, status="live", finish=None), goal(1)) == [1]
    assert shown(scored(0, 3, finish="awarded"), goal(1)) == [1]
    assert shown(scored(None, None), goal(1)) == [1]
