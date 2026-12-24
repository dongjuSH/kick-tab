"""What each lineup player did in the match (04 lineup stage 2, 2026-12-17).

Decided here from the stored record only, so no screen guesses a substitution from minutes:
- events are joined by provider player id, never by name (a substitution's `player` goes off
  and its `assist` comes on);
- goals follow the timeline's rules: a missed penalty is no goal, an own goal is listed but
  never counted, a cancelled goal has no goal event (the provider keeps only its VAR event),
  and kicks of a penalty shootout are not goals of the match. A goal next to a cancelled one of
  the same player is kept: in the stored records it is another goal, and the score counts it
  (fixtures 1570371 and 1570473);
- a player may come on and go off any number of times (fixture 1570410).
"""

from collections.abc import Iterable, Sequence
from typing import Any

from app.models.fixture import Fixture
from app.models.match_detail import FixtureEvent
from app.schemas.match_detail import (
    LineupPlayer,
    Participation,
    PlayerEvent,
    PlayerEventKind,
    PlayerMatchStats,
    TeamLineup,
)
from app.services.match_videos import NORMAL_FINISHES
from app.services.provider_corrections import goal_not_scored

NOT_STARTED = ("scheduled", "postponed", "cancelled")


def in_shootout(event: FixtureEvent) -> bool:
    """A kick of a penalty shootout. The provider files it as a goal event, with minutes that
    count on from the last one played (91, 92, ... also after a match without extra time)."""
    return "shootout" in (event.comments or "").casefold()


def provider_id(value: Any) -> int | None:
    """A usable provider id: lineups give 0 for a player or coach the provider does not know."""
    return value if type(value) is int and value > 0 else None


def _positive(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def is_substitution(event: FixtureEvent) -> bool:
    return event.type.casefold() == "subst"


def is_goal(event: FixtureEvent) -> bool:
    """A goal of the match itself, own goals included (filed under the side it counts for)."""
    return (
        event.type.casefold() == "goal"
        and event.detail != "Missed Penalty"
        and not in_shootout(event)
    )


def _within_a_minute(one: FixtureEvent, other: FixtureEvent) -> bool:
    """Same half and at most a minute apart: 45+5' is not the 50th minute."""
    if ((one.elapsed or 0) <= 45) != ((other.elapsed or 0) <= 45):
        return False
    minutes = [(e.elapsed or 0) + (e.extra or 0) for e in (one, other)]
    return abs(minutes[0] - minutes[1]) <= 1


def _added_time_lost(goal: FixtureEvent, var: FixtureEvent) -> bool:
    """The goal is filed right after the taken-back penalty of added time, at the bare last
    minute of that half (1552744: cancelled at 90+13', then a goal at 90')."""
    return (
        goal.elapsed in (45, 90)
        and goal.elapsed == var.elapsed
        and not goal.extra
        and bool(var.extra)
        and goal.seq > var.seq
    )


def shown_events(fixture: Fixture, events: Sequence[FixtureEvent]) -> list[FixtureEvent]:
    """The stored timeline without the goals that never counted (2026-12-20).

    Next to a penalty taken back by VAR the provider may file a "Normal Goal" naming nobody
    (11 matches of 2026-27, e.g. 1570476: cancelled at 4', goal at 5'), and keeps it. An
    unnamed goal alone proves nothing: 7 of the 19 stored ones did count. So one is hidden
    only within a minute of a penalty of the same side taken back (or after it without its
    added time, `_added_time_lost`), when that side has more goals than its final score and
    every such goal is surplus. Only matches decided in normal
    time: a stored score may lack extra-time goals (1485260). A named goal is never hidden;
    the provider takes those back later (`goal_recheck_targets`). Single matches checked by
    hand are in `provider_corrections`.
    """
    if fixture.status != "finished" or fixture.finish_type != "normal":
        return list(events)
    hidden: set[int] = set()
    for team_id, score in (
        (fixture.home_team_id, fixture.goals_home),
        (fixture.away_team_id, fixture.goals_away),
    ):
        if score is None:
            continue
        side = [e for e in events if e.team_id == team_id]
        goals = [e for e in side if is_goal(e)]
        taken_back = [
            e
            for e in side
            if e.type.casefold() == "var" and e.detail == "Penalty cancelled"
        ]
        phantom = [
            e.seq
            for e in goals
            if e.player_id is None
            and not e.player_name
            and (
                goal_not_scored(e)
                or any(_within_a_minute(e, v) or _added_time_lost(e, v) for v in taken_back)
            )
        ]
        if len(phantom) <= len(goals) - score:
            hidden.update(phantom)
    return [e for e in events if e.seq not in hidden]


def _player_kind(event: FixtureEvent) -> PlayerEventKind | None:
    """What a goal or card event is for its `player` (same rules as the timeline icons)."""
    kind = event.type.casefold()
    if kind == "goal":
        if not is_goal(event):
            return None
        return "own_goal" if event.detail == "Own Goal" else "goal"
    if kind == "card" and event.detail:
        return "yellow" if event.detail == "Yellow Card" else "red"
    return None


def player_events(events: Iterable[FixtureEvent]) -> dict[int, list[PlayerEvent]]:
    """Each player's events in the order they happened. Within a minute the provider's order
    is kept (a half-time substitution is filed at 45' after the 45+2' events)."""
    found: dict[int, list[PlayerEvent]] = {}

    def add(player_id: Any, kind: PlayerEventKind, event: FixtureEvent) -> None:
        key = provider_id(player_id)
        if key is not None:
            found.setdefault(key, []).append(
                PlayerEvent(kind=kind, elapsed=event.elapsed, extra=event.extra)
            )

    for event in sorted(events, key=lambda e: (e.elapsed is None, e.elapsed or 0, e.seq)):
        if is_substitution(event):
            add(event.player_id, "sub_out", event)
            add(event.assist_id, "sub_in", event)
            continue
        kind = _player_kind(event)
        if kind is None:
            continue
        add(event.player_id, kind, event)
        if kind == "goal":
            add(event.assist_id, "assist", event)
    return found


def raw_statistics(blocks: Iterable[dict[str, Any]], team_id: int) -> dict[int, dict[str, Any]]:
    """The provider's statistics of one team's players as stored, unused players included."""
    found: dict[int, dict[str, Any]] = {}
    for block in blocks:
        if (block.get("team") or {}).get("id") != team_id:
            continue
        for entry in block.get("players") or []:
            key = provider_id((entry.get("player") or {}).get("id"))
            if key is not None:
                found[key] = (entry.get("statistics") or [{}])[0] or {}
    return found


def _minutes(stats: dict[str, Any] | None) -> int | None:
    return _positive(((stats or {}).get("games") or {}).get("minutes"))


def _rating(stats: dict[str, Any] | None) -> float | None:
    """The provider rating; "0" is its placeholder for a player without one."""
    value = ((stats or {}).get("games") or {}).get("rating")
    try:
        return float(value) or None if value is not None else None
    except (TypeError, ValueError):
        return None


def _starters_covered(
    lineup: TeamLineup, blocks: Iterable[dict[str, Any]], team_id: int
) -> bool:
    """The team's statistics are there in full, as its starters show: every one has minutes or a
    rating. The provider files some under another id (or 0) than in the lineup, so a starter
    without a row is covered by a row of someone who played and is not in the lineup."""
    listed = {p.player_id for p in (*lineup.start_xi, *lineup.substitutes) if p.player_id}
    played: set[int] = set()
    strangers = 0
    for block in blocks:
        if (block.get("team") or {}).get("id") != team_id:
            continue
        for entry in block.get("players") or []:
            row = (entry.get("statistics") or [{}])[0] or {}
            if not _minutes(row) and _rating(row) is None:
                continue
            key = provider_id((entry.get("player") or {}).get("id"))
            if key in listed:
                played.add(key)
            else:
                strangers += 1
    missing = sum(p.player_id not in played for p in lineup.start_xi)
    return bool(lineup.start_xi) and missing <= strangers


def _match_stats(stats: dict[str, Any] | None, events: Sequence[PlayerEvent]) -> PlayerMatchStats:
    """The five numbers of the record window plus captain and red cards. With a statistics row
    of a player who played, an empty count is 0 (the provider leaves it out); without one only
    what an event confirms is given. An event newer than the row (live) raises the count."""
    minutes, rating = _minutes(stats), _rating(stats)
    given = bool(minutes) or rating is not None
    block = stats if given and stats else {}

    def count(kind: PlayerEventKind, value: Any) -> int | None:
        listed = sum(event.kind == kind for event in events)
        if given:
            return max(_positive(value) or 0, listed)
        return listed or None

    goals, cards = block.get("goals") or {}, block.get("cards") or {}
    return PlayerMatchStats(
        minutes=minutes if given else None,
        rating=rating,
        goals=count("goal", goals.get("total")),
        assists=count("assist", goals.get("assists")),
        yellow_cards=count("yellow", cards.get("yellow")),
        red_cards=count("red", cards.get("red")),
        captain=((stats or {}).get("games") or {}).get("captain") is True,
    )


def _came_on(events: Sequence[PlayerEvent]) -> bool:
    return any(event.kind == "sub_in" for event in events)


def _appeared(events: Sequence[PlayerEvent], stats: dict[str, Any] | None) -> bool:
    """A substitute played: he came on, has minutes or a rating, or did something only a player
    on the pitch can do. A card proves nothing (it is also shown to the bench)."""
    return (
        bool(_minutes(stats))
        or _rating(stats) is not None
        or any(event.kind not in ("yellow", "red") for event in events)
    )


def _substitutions_complete(fixture: Fixture, team_id: int, events: Iterable[FixtureEvent]) -> bool:
    """The team has substitution events and none of them misses an id. One whose team is not
    known may be this team's, so it counts as missing for both."""
    known = False
    for event in events:
        if not is_substitution(event):
            continue
        if event.team_id == team_id:
            known = True
        elif event.team_id in (fixture.home_team_id, fixture.away_team_id):
            continue
        else:
            return False
        if provider_id(event.player_id) is None or provider_id(event.assist_id) is None:
            return False
    return known


def with_match_facts(
    fixture: Fixture,
    lineup: TeamLineup,
    blocks: Iterable[dict[str, Any]],
    events: Sequence[FixtureEvent],
    *,
    final: bool,
) -> TeamLineup:
    """One team's lineup with every player's participation, events and match numbers. `final`:
    the stored record was read in the match's present status; an older one (read while live)
    may lack the last substitutions, so it never proves that a substitute did not play."""
    if fixture.status in NOT_STARTED:
        return lineup  # nothing has happened yet
    team_id = fixture.home_team_id if lineup.side == "home" else fixture.away_team_id
    blocks = list(blocks)
    stats = raw_statistics(blocks, team_id)
    by_player = player_events(events)

    def of(player: LineupPlayer) -> tuple[list[PlayerEvent], dict[str, Any] | None]:
        if player.player_id is None:
            return [], None
        return by_player.get(player.player_id, []), stats.get(player.player_id)

    complete = (
        final
        # Without the team's statistics (none, or a part; mostly early cup rounds) nothing would
        # show that a substitution is missing, and in those cups they often are (Copa del Rey
        # 2026-27: 4 of 54 teams), so nobody is said not to have played (Codex B, N22).
        and _starters_covered(lineup, blocks, team_id)
        and fixture.status == "finished"
        and fixture.finish_type in NORMAL_FINISHES
        and _substitutions_complete(fixture, team_id, events)
        # A substitute who played without a coming-on event: events are missing, so nobody
        # else's absence from them proves anything.
        and not any(
            _appeared(own, own_stats) and not _came_on(own)
            for own, own_stats in map(of, lineup.substitutes)
        )
    )

    def participation(player: LineupPlayer) -> Participation:
        own, own_stats = of(player)
        if _appeared(own, own_stats):
            return "played"
        if fixture.status == "live":
            return "waiting"
        if complete and player.player_id is not None:
            return "unused"
        return "unknown"

    def filled(player: LineupPlayer, state: Participation) -> LineupPlayer:
        own, own_stats = of(player)
        return player.model_copy(
            update={
                "participation": state,
                "events": own,
                "stats": _match_stats(own_stats, own),
            }
        )

    return lineup.model_copy(
        update={
            "start_xi": [filled(p, "starter") for p in lineup.start_xi],
            "substitutes": [filled(p, participation(p)) for p in lineup.substitutes],
        }
    )
