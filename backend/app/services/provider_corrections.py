"""Provider errors of single matches, corrected by hand from a named source (2026-12-20).

Only for an error no general rule can tell from a correct record. Each entry names the wrong
value as the provider gives it: once the provider changes it, the entry no longer applies.
"""

from app.models.match_detail import FixtureEvent

# fixture id -> (team id, minute) of an unnamed goal that was not scored.
_GOALS_NOT_SCORED: dict[int, tuple[int, int]] = {
    # Hapoel Beer-Sheva 2-0 Vikingur Reykjavik (2026-07-29): both goals were the home side's,
    # 65' and 80'. skysports.com/football/hapoel-beer-sheva-vs-vikingur-reykjavik/live/558236
    1589422: (278, 90),
}

# fixture id -> (goals as given, goals after extra time).
_SCORES: dict[int, tuple[tuple[int, int], tuple[int, int]]] = {
    # Hamburger SV 1-1 Holstein Kiel, 2-4 on penalties (2025-12-03): the provider leaves out the
    # extra-time goals (107', 118'). datencenter.dfb.de/en/data-center/dfb-pokal/2025-26/1/2412762
    1485260: ((0, 0), (1, 1)),
}


def goal_not_scored(event: FixtureEvent) -> bool:
    return (
        _GOALS_NOT_SCORED.get(event.fixture_id) == (event.team_id, event.elapsed)
        and event.player_id is None
        and not event.player_name
    )


def corrected_goals(
    fixture_id: int, home: int | None, away: int | None
) -> tuple[int | None, int | None]:
    given, correct = _SCORES.get(fixture_id, (None, None))
    return correct if correct is not None and (home, away) == given else (home, away)
