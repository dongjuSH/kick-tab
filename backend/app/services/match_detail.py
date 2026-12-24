"""Match detail blocks: storage, read model and the one-off supplement (MAT-002·004).

Collection (guide §6.5):
- the live sync stores the events of the live answer and every block of `/fixtures?ids=`
  answers (matches that just finished are read that way), at no extra request;
- the `fixture_details` job reads recently finished matches still missing a final record, and
  reads again those whose goals do not add up to the score (`goal_recheck_targets`);
- opening a page fetches `/fixtures?id=` once when nothing usable is stored (see
  `detail_fetch_due`), merging concurrent requests. Nothing is fetched before kickoff: the
  page only reads the lineup stored by the shared `prematch_lineups` job before kickoff.
  A failure keeps stored data and only sets `last_failed_at`, which also holds back further
  attempts for a while.
"""

import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import unescape
from typing import Any

from sqlalchemy import delete, func, insert, or_, select, text, update
from sqlalchemy.orm import Session

from app.core.locks import single_flight
from app.models.fixture import Fixture
from app.models.lineup_records import CoachNameKo
from app.models.match_detail import FixtureDetail, FixtureEvent
from app.models.reference import Competition, CompetitionSeason
from app.models.team_detail import TeamCoach
from app.providers.api_football import ApiFootballClient, ApiFootballError
from app.schemas.match_detail import (
    NO_MATCH_STATS,
    BlockStatus,
    EventsBlock,
    KitColors,
    LineupPlayer,
    LineupsBlock,
    MatchEvent,
    MatchRecords,
    PlayerRating,
    PlayersBlock,
    Side,
    StatisticsBlock,
    StatRow,
    TeamLineup,
)
from app.services.coach_names import (
    coach_name_by_name,
    coach_rows,
    name_words,
    same_coach_name,
    shown_coach_name,
)
from app.services.fixtures import upsert_fixture_items
from app.services.images import player_image
from app.services.lineup_facts import (
    in_shootout,
    is_goal,
    provider_id,
    shown_events,
    with_match_facts,
)
from app.services.match_videos import NORMAL_FINISHES
from app.services.name_ko import player_names_ko
from app.services.reference import managed_seasons

logger = logging.getLogger(__name__)

ClientFactory = Callable[[], ApiFootballClient]

# A failed lookup is not repeated for this long, however many visitors open the page.
FAILURE_COOLDOWN = timedelta(minutes=5)
# A live match is re-read on request at most this often (the live sync runs every minute).
LIVE_REFRESH = timedelta(seconds=90)
# Statuses whose record is final once fetched in that status.
FINAL_STATUSES = ("finished", "abandoned")
BEFORE_KICKOFF = ("scheduled", "postponed")
# Match states whose page shows lineups (frontend `areasOf`: the record tabs of live and
# finished matches — an abandoned one shows only its timeline — and the official lineup card
# of a scheduled one, `HeadToHeadSection`). Postponed and cancelled matches show none.
LINEUP_SCREEN_STATUSES = ("scheduled", "live", "finished")

# Display order: the Figma rows first (점유율·전체 슈팅·유효 슈팅·코너킥·파울·오프사이드·패스),
# then the other provider types; unknown types keep the provider order after these.
STAT_ORDER = (
    "Ball Possession",
    "Total Shots",
    "Shots on Goal",
    "Corner Kicks",
    "Fouls",
    "Offsides",
    "Total passes",
    "Shots off Goal",
    "Blocked Shots",
    "Shots insidebox",
    "Shots outsidebox",
    "Goalkeeper Saves",
    "Passes accurate",
    "Passes %",
    "Yellow Cards",
    "Red Cards",
    "expected_goals",
    "goals_prevented",
)
EVENT_TYPES = {"goal": "goal", "card": "card", "subst": "subst", "var": "var"}
# Lineup slot "row:column" and a 6-digit hex colour (provider kit colours come without "#").
GRID = re.compile(r"\d{1,2}:\d{1,2}")
HEX = re.compile(r"[0-9a-fA-F]{6}")


# ---- storage ---------------------------------------------------------------------------


def _event_rows(fixture_id: int, events: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Provider events in provider order without exact repeats (no provider event id)."""
    rows: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for event in events:
        time = event.get("time") or {}
        player = event.get("player") or {}
        assist = event.get("assist") or {}
        row = {
            "elapsed": time.get("elapsed"),
            "extra": time.get("extra"),
            "team_id": (event.get("team") or {}).get("id"),
            "player_name": player.get("name"),
            "assist_name": assist.get("name"),
            # Provider ids (⑥ 2026-12-10): the Korean name is joined by id, never by name.
            "player_id": _int(player.get("id")),
            "assist_id": _int(assist.get("id")),
            "type": str(event.get("type") or "").strip() or "unknown",
            "detail": event.get("detail"),
            "comments": event.get("comments"),
        }
        key = tuple(row.values())
        if key in seen:
            continue
        seen.add(key)
        rows.append({"fixture_id": fixture_id, "seq": len(rows), **row})
    return rows


# Fields that must agree for a stored event and a provider event to be the same event.
_EVENT_MATCH = (
    "elapsed", "extra", "team_id", "type", "detail", "player_name", "assist_name", "comments",
)
_EVENT_IDS = ("player_id", "assist_id")
_SUBST_NUMBER = re.compile(r"\s*\d+$")  # 'Substitution 2' -> 'Substitution'


def save_events(session: Session, fixture_id: int, events: Iterable[dict[str, Any]]) -> None:
    """Replace a timeline, keeping known IDs on uniquely matched events with omitted IDs."""
    rows = _event_rows(fixture_id, events)
    removed = session.execute(
        delete(FixtureEvent)
        .where(FixtureEvent.fixture_id == fixture_id)
        .returning(*(getattr(FixtureEvent, key) for key in (*_EVENT_MATCH, *_EVENT_IDS)))
    ).mappings()
    # DELETE RETURNING sees IDs written by a concurrent backfill before the row was removed.
    previous = {}
    for row in removed:
        key = tuple(row[field] for field in _EVENT_MATCH)
        previous[key] = None if key in previous else row
    keys = [tuple(row[field] for field in _EVENT_MATCH) for row in rows]
    counts = Counter(keys)
    for row, key in zip(rows, keys, strict=True):
        old = previous.get(key)
        if old is None or counts[key] != 1:
            continue
        if any(row[field] is not None and old[field] not in (None, row[field])
               for field in _EVENT_IDS):
            continue
        for field in _EVENT_IDS:
            if row[field] is None:
                row[field] = old[field]
    if rows:
        session.execute(insert(FixtureEvent), rows)


def fill_event_ids(session: Session, fixture_id: int, events: list[dict[str, Any]]) -> str:
    """Fill the empty `player_id`·`assist_id` of a stored timeline from a provider answer,
    nothing else (Codex 2026-12-12: the backfill must not replace stored records).

    Only when the answer pairs one-to-one with the stored events on _EVENT_MATCH and on every
    id already stored. The order is not compared: the provider lists events of the same
    minute in a different order from one answer to the next and numbers the substitutions
    ('Substitution 2') again each time (2026-12-13, 43 matches left unfilled), so a
    substitution's number is not compared either. Events that are the same on every compared
    field form one group; a group whose answers disagree on the ids is left empty. Returns
    'filled' (n ids written), 'unchanged' (nothing to fill), 'empty' (no events in the
    answer) or 'mismatch' (left as stored).
    """
    given = _event_rows(fixture_id, events)
    if not given:
        return "empty"
    stored = session.scalars(select(FixtureEvent).where(FixtureEvent.fixture_id == fixture_id)
                             .order_by(FixtureEvent.seq)).all()

    def event_key(event: Any) -> tuple:
        get = event.get if isinstance(event, dict) else lambda k: getattr(event, k)
        values = {k: get(k) for k in _EVENT_MATCH}
        if values["type"] == "subst" and values["detail"]:
            values["detail"] = _SUBST_NUMBER.sub("", values["detail"])
        return tuple(values[k] for k in _EVENT_MATCH)

    groups: dict[tuple, list[dict[str, Any]]] = {}
    for new in given:
        groups.setdefault(event_key(new), []).append(new)
    if Counter(event_key(row) for row in stored) != Counter(
        {key: len(group) for key, group in groups.items()}
    ):
        return "mismatch"
    pairs: list[tuple[FixtureEvent, dict[str, Any]]] = []
    for row in stored:
        group = groups[event_key(row)]
        if any({new[key] for new in group} != {group[0][key]} for key in _EVENT_IDS):
            continue  # identical events with different ids: which is which is unknown
        new = group[0]
        for key in _EVENT_IDS:
            if getattr(row, key) is not None and getattr(row, key) != new[key]:
                return "mismatch"
        pairs.append((row, new))
    # Each id is written by a conditional update that checks the event as read above, the
    # empty id and the other id (empty or the answer's) again, so a timeline another job
    # changed after the comparison is never given another player's id (Codex 2026-12-12).
    filled = 0
    for row, new in pairs:
        for key in _EVENT_IDS:
            if getattr(row, key) is not None or new[key] is None:
                continue
            column = getattr(FixtureEvent, key)
            other_key = "assist_id" if key == "player_id" else "player_id"
            other = getattr(FixtureEvent, other_key)
            same = [getattr(FixtureEvent, k).is_not_distinct_from(getattr(row, k))
                    for k in _EVENT_MATCH]
            same.append(or_(other.is_(None), other.is_not_distinct_from(new[other_key])))
            filled += session.execute(
                update(FixtureEvent)
                .where(FixtureEvent.fixture_id == fixture_id, FixtureEvent.seq == row.seq,
                       column.is_(None), *same)
                .values({key: new[key]})
                .execution_options(synchronize_session=False)
            ).rowcount
    for row in stored:
        session.expire(row)
    return "filled" if filled else "unchanged"


def store_fixture_records(
    session: Session,
    items: Iterable[dict[str, Any]],
    now: datetime,
    *,
    listed_live: bool = False,
) -> set[int]:
    """Store fixture rows and detail blocks from the same accepted provider items.

    A live answer carries events only; `/fixtures?id(s)=` answers carry all four blocks.
    Return the fixture IDs actually accepted so jobs can recheck or report missing records.
    `listed_live`: the items are the provider's live list (in play now, see LIVE_MAX_AGE).
    """
    accepted = upsert_fixture_items(session, items, now, listed_live=listed_live)
    # The status each fixture row was stored with (the live-code rules of upsert_fixture_items
    # decide it, not the provider code alone).
    stored = dict(
        session.execute(
            select(Fixture.id, Fixture.status).where(
                Fixture.id.in_([item["fixture"]["id"] for item in accepted])
            )
        ).all()
    ) if accepted else {}
    for item in accepted:
        fixture_id = item["fixture"]["id"]
        if "events" in item:
            save_events(session, fixture_id, item.get("events") or [])
        if not all(key in item for key in ("lineups", "statistics", "players")):
            continue
        row = session.get(FixtureDetail, fixture_id) or FixtureDetail(fixture_id=fixture_id)
        row.statistics = item.get("statistics") or []
        row.lineups = item.get("lineups") or []
        row.players = item.get("players") or []
        row.fetched_at = now
        row.fetched_status = stored[fixture_id]
        row.last_failed_at = None
        session.add(row)
    return {item["fixture"]["id"] for item in accepted}


# ---- final record after the finish (fixture_details job) -------------------------------

# Matches that finished within this window and still lack a final record are read once.
FINAL_RECORD_WINDOW = timedelta(days=2)
FINAL_RECORD_RETRY = timedelta(minutes=10)
# The final record is read right after the whistle, and the provider may take a goal back later
# (1557524, 2026-12-20: a 90+5' goal nobody scored). Within the same window a match whose goals
# differ from its score is read again this often, whether the last read succeeded or not.
GOAL_RECHECK = timedelta(hours=3)


def _final_record_query(now: datetime):
    return (
        select(Fixture.id)
        .outerjoin(FixtureDetail, FixtureDetail.fixture_id == Fixture.id)
        .where(
            Fixture.status.in_(FINAL_STATUSES),
            Fixture.kickoff_at >= now - FINAL_RECORD_WINDOW,
            or_(
                FixtureDetail.fixture_id.is_(None),
                FixtureDetail.fetched_status.is_distinct_from(Fixture.status),
            ),
            or_(
                FixtureDetail.fetched_status == "scheduled",
                FixtureDetail.last_failed_at.is_(None),
                FixtureDetail.last_failed_at < now - FINAL_RECORD_RETRY,
            ),
        )
        .order_by(Fixture.kickoff_at)
    )


def _stored_goals(team_id):
    """Goals on the stored timeline for one side (the SQL of `lineup_facts.is_goal`)."""
    return (
        select(func.count())
        .where(
            FixtureEvent.fixture_id == Fixture.id,
            FixtureEvent.team_id == team_id,
            func.lower(FixtureEvent.type) == "goal",
            FixtureEvent.detail.is_distinct_from("Missed Penalty"),
            func.coalesce(FixtureEvent.comments, "").not_ilike("%shootout%"),
        )
        .correlate(Fixture)
        .scalar_subquery()
    )


def _goal_recheck_query(now: datetime):
    """Matches with a final record whose goals differ from the score. One without a timeline
    at all is left out: the provider does not cover its events."""
    return (
        select(Fixture.id)
        .join(FixtureDetail, FixtureDetail.fixture_id == Fixture.id)
        .where(
            Fixture.status == "finished",
            Fixture.finish_type.in_(sorted(NORMAL_FINISHES)),
            Fixture.kickoff_at >= now - FINAL_RECORD_WINDOW,
            FixtureDetail.fetched_status == Fixture.status,
            FixtureDetail.fetched_at < now - GOAL_RECHECK,
            or_(
                FixtureDetail.last_failed_at.is_(None),
                FixtureDetail.last_failed_at < now - GOAL_RECHECK,
            ),
            select(FixtureEvent.seq).where(FixtureEvent.fixture_id == Fixture.id).exists(),
            or_(
                _stored_goals(Fixture.home_team_id) != Fixture.goals_home,
                _stored_goals(Fixture.away_team_id) != Fixture.goals_away,
            ),
        )
        .order_by(Fixture.kickoff_at)
    )


def goal_recheck_targets(session: Session, now: datetime) -> list[int]:
    return list(session.scalars(_goal_recheck_query(now).limit(100)))


_BLOCKS = ("statistics", "lineups", "players")


def _teams(block: Any) -> set[Any]:
    return {(entry.get("team") or {}).get("id") for entry in block or []}


def _complete_answer(session: Session, fixture_id: int, item: dict[str, Any]) -> bool:
    """Whether a re-read answer can replace the stored record. Every block must be there (a
    missing key would store the timeline without moving `fetched_at`, so the match would be
    due again at the next run), with every side the stored block has."""
    if any(not isinstance(item.get(key), list) for key in ("events", *_BLOCKS)):
        return False
    row = session.get(FixtureDetail, fixture_id)
    if row is not None and any(_teams(getattr(row, k)) - _teams(item[k]) for k in _BLOCKS):
        return False
    if item["events"]:
        return True
    # An empty timeline is a correction only for 0-0 with nothing but goals stored.
    goals = item.get("goals") or {}
    stored = session.scalars(select(FixtureEvent).where(FixtureEvent.fixture_id == fixture_id))
    return (goals.get("home"), goals.get("away")) == (0, 0) and all(map(is_goal, stored))


def without_lost_blocks(
    session: Session, items: Iterable[dict[str, Any]], rechecked: set[int]
) -> list[dict[str, Any]]:
    """Leave out the re-read matches whose answer would lose stored records: the job counts
    them as missing, the stored record stays and the next try waits for `GOAL_RECHECK`."""
    return [
        item
        for item in items
        if (fixture_id := (item.get("fixture") or {}).get("id")) not in rechecked
        or _complete_answer(session, fixture_id, item)
    ]


def needs_final_records(session: Session, now: datetime) -> bool:
    return any(
        session.scalar(query(now).limit(1)) is not None
        for query in (_final_record_query, _goal_recheck_query)
    )


def final_record_targets(session: Session, now: datetime) -> list[int]:
    return list(session.scalars(_final_record_query(now).limit(100)))


def mark_record_failures(
    session: Session, fixture_ids: Iterable[int], now: datetime, *, prematch: bool = False
) -> None:
    ids = sorted(set(fixture_ids))
    if prematch:
        # Keep this check locked through the detail write, so a pre-match failure cannot
        # overwrite a live lookup's failure/success after the fixture changes status.
        ids = list(session.scalars(
            select(Fixture.id).where(Fixture.id.in_(ids), Fixture.status == "scheduled")
            .order_by(Fixture.id).with_for_update()
        ))
    for fixture_id in ids:
        row = session.get(FixtureDetail, fixture_id) or FixtureDetail(fixture_id=fixture_id)
        # `scheduled` also identifies a pre-match attempt with no successful lineup yet.
        # A first full-record failure drops that marker; its own cooldown then applies.
        if prematch:
            row.fetched_status = "scheduled"
        elif row.fetched_status == "scheduled":
            row.fetched_status = None
        row.last_failed_at = now
        session.add(row)


# ---- official lineup before kickoff (prematch_lineups job, 04 8) -------------------------

# Checks at 40, 30, 20, 10 and 0 minutes before kickoff (PRD / feature spec, user check
# 2026-12-06): at most five per match, kept after the first lineup to catch corrections.
# The job runs every five minutes on the clock and every kickoff is on a five-minute mark,
# so each check falls in exactly one run; a missed run is not made up.
PREMATCH_CHECKS = (40, 30, 20, 10, 0)
PREMATCH_SLACK = timedelta(minutes=2, seconds=30)
# A failed check counts for the lineup state only within the check span (plus a margin).
PREMATCH_SPAN = timedelta(minutes=45)


def _prematch_query(now: datetime):
    windows = [
        Fixture.kickoff_at.between(
            now + timedelta(minutes=m) - PREMATCH_SLACK,
            now + timedelta(minutes=m) + PREMATCH_SLACK - timedelta(microseconds=1),
        )
        for m in PREMATCH_CHECKS
    ]
    return (
        select(Fixture.id)
        .join(Competition, Competition.id == Fixture.competition_id)
        .join(CompetitionSeason, (CompetitionSeason.competition_id == Fixture.competition_id)
              & (CompetitionSeason.season == Fixture.season))
        .where(
            Fixture.status == "scheduled",
            func.upper(func.trim(Fixture.status_short_raw)) == "NS",
            Competition.active.is_(True),
            CompetitionSeason.availability == "available",
            Fixture.season.in_(managed_seasons()),
            or_(*windows),
        )
        .order_by(Fixture.kickoff_at, Fixture.id)
    )


def needs_prematch_lineups(session: Session, now: datetime) -> bool:
    return session.scalar(_prematch_query(now).limit(1)) is not None


def prematch_lineup_targets(session: Session, now: datetime) -> list[int]:
    """Scheduled matches with a check due now (postponed, cancelled, unknown and started
    matches are left out: the live and final paths own a match from kickoff)."""
    return list(session.scalars(_prematch_query(now)))


def store_prematch_lineups(
    session: Session, items: Iterable[dict[str, Any]], now: datetime
) -> tuple[set[int], set[int]]:
    """Store a pre-kickoff answer only while the stored fixture is still scheduled. The
    lineup changes only when provided, so an empty answer never wipes a lineup already shown.
    Returns (accepted ids, ids whose lineup was stored)."""
    items = list(items)
    accepted = upsert_fixture_items(session, items, now, only_if_scheduled=True)
    ids = [item["fixture"]["id"] for item in accepted]
    status = dict(
        session.execute(select(Fixture.id, Fixture.status).where(Fixture.id.in_(ids))).all()
    ) if ids else {}
    stored: set[int] = set()
    for item in accepted:
        fixture_id = item["fixture"]["id"]
        lineups = item.get("lineups") or []
        if status.get(fixture_id) != "scheduled":
            continue  # started or moved meanwhile (other paths own it)
        row = session.get(FixtureDetail, fixture_id)
        if not lineups:
            if row is not None:
                row.last_failed_at = None  # a successful empty check means not published yet
                row.fetched_status = "scheduled"
            continue  # never erase a lineup already shown
        row = row or FixtureDetail(fixture_id=fixture_id)
        row.lineups = lineups
        row.statistics = row.statistics or []
        row.players = row.players or []
        row.fetched_at = now
        row.fetched_status = "scheduled"
        row.last_failed_at = None
        session.add(row)
        stored.add(fixture_id)
    # A status transition while the HTTP request was in flight is not a missing answer.
    advanced = session.scalars(select(Fixture.id).where(
        Fixture.id.in_([(item.get("fixture") or {}).get("id") for item in items]),
        Fixture.status != "scheduled",
    ))
    return set(ids) | set(advanced), stored


# ---- supplement on request ------------------------------------------------------------


def detail_fetch_due(fixture: Fixture, row: FixtureDetail | None, now: datetime) -> bool:
    """Whether opening the page should read the provider once (no request otherwise)."""
    prematch = row is not None and row.fetched_status == "scheduled"
    if (row is not None and not prematch and row.last_failed_at
            and now - row.last_failed_at < FAILURE_COOLDOWN):
        return False
    fetched = row is not None and row.fetched_at is not None
    if fixture.status in FINAL_STATUSES:
        # Once per final status: a record taken while live is replaced by the final one.
        return not fetched or row.fetched_status != fixture.status
    if fixture.status == "live":
        return not fetched or prematch or now - row.fetched_at > LIVE_REFRESH
    # Scheduled, postponed, cancelled, unknown: no record to read (MAT-004 rule 4).
    return False


def ensure_records(
    session: Session, fixture: Fixture, now: datetime, client_factory: ClientFactory
) -> None:
    """Fetch the detail record once if due. Never raises for provider failures."""
    if not detail_fetch_due(fixture, session.get(FixtureDetail, fixture.id), now):
        return
    session.commit()  # end the read transaction before taking the lock
    with single_flight(session, f"kicktab-detail:{fixture.id}"):
        session.expire_all()
        fresh = session.get(Fixture, fixture.id)
        row = session.get(FixtureDetail, fixture.id)
        if fresh is None or not detail_fetch_due(fresh, row, now):
            return  # another request fetched it while this one waited
        client = client_factory()
        try:
            result = client.get("/fixtures", {"id": fixture.id, "timezone": "UTC"})
            items = result.response or []
            if not items:
                raise ApiFootballError(f"API-Football returned no fixture {fixture.id}")
        except ApiFootballError as exc:
            logger.warning("Detail fetch for fixture %s failed: %s", fixture.id, type(exc).__name__)
            mark_record_failures(session, [fixture.id], now)
            return
        finally:
            logger.info(
                "Detail fetch for fixture %s: %d request(s)", fixture.id, client.request_count
            )
            client.close()
        if fixture.id not in store_fixture_records(session, items, now):
            mark_record_failures(session, [fixture.id], now)
    session.expire_all()


# ---- read side --------------------------------------------------------------------------


def _side(fixture: Fixture, team_id: Any) -> Side | None:
    if team_id == fixture.home_team_id:
        return "home"
    if team_id == fixture.away_team_id:
        return "away"
    return None


def _number(value: Any) -> tuple[float | None, bool]:
    """Provider statistic value -> (number, is_percent). Missing stays None, never 0."""
    if value is None or isinstance(value, bool):
        return None, False
    if isinstance(value, int | float):
        return float(value), False
    text = str(value).strip()
    percent = text.endswith("%")
    try:
        return float(text.rstrip("%")), percent
    except ValueError:
        return None, False


def _statistics(fixture: Fixture, blocks: list[dict[str, Any]]) -> list[StatRow]:
    values: dict[str, dict[str, tuple[float | None, bool]]] = {}
    order: list[str] = []
    for block in blocks:
        side = _side(fixture, (block.get("team") or {}).get("id"))
        if side is None:
            continue
        for stat in block.get("statistics") or []:
            key = str(stat.get("type") or "").strip()
            if not key:
                continue
            if key not in values:
                values[key] = {}
                order.append(key)
            values[key][side] = _number(stat.get("value"))
    rank = {key: index for index, key in enumerate(STAT_ORDER)}
    rows: list[StatRow] = []
    for key in sorted(order, key=lambda k: (rank.get(k, len(rank)), order.index(k))):
        home, home_pct = values[key].get("home", (None, False))
        away, away_pct = values[key].get("away", (None, False))
        if home is None and away is None:
            continue  # the type is listed but no value was given: nothing to show
        rows.append(StatRow(key=key, home=home, away=away, percent=home_pct or away_pct))
    return rows


def _name(value: Any) -> str | None:
    """Provider name as given, with HTML entities decoded ("O&apos;Reilly" -> "O'Reilly").
    The Korean name of ⑥ replaces it by provider id in `read_records`."""
    if not isinstance(value, str) or not value.strip():
        return None
    return unescape(value).strip()


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _grid(value: Any) -> str | None:
    """Provider slot "row:column" as given (checked on screen); anything else is null."""
    return value.strip() if isinstance(value, str) and GRID.fullmatch(value.strip()) else None


def _players(entries: list[dict[str, Any]]) -> list[LineupPlayer]:
    players: list[LineupPlayer] = []
    for entry in entries:
        player = entry.get("player") or {}
        name = _name(player.get("name"))
        if name is None:
            continue
        players.append(
            LineupPlayer(
                player_id=provider_id(player.get("id")),
                number=player.get("number"),
                name=name,
                position=player.get("pos"),
                grid=_grid(player.get("grid")),
                # What he did in the match is added by `with_match_facts`.
                participation="not_started",
                events=[],
                stats=NO_MATCH_STATS,
            )
        )
    return players


def _hex(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip().lstrip("#")
    return f"#{text.lower()}" if HEX.fullmatch(text) else None


def _colors(team: dict[str, Any]) -> KitColors | None:
    """Outfield colours only: the goalkeeper wears the team colour too (user decision)."""
    player = ((team.get("colors") or {}).get("player")) or {}
    primary = _hex(player.get("primary"))
    if primary is None:
        return None
    return KitColors(
        primary=primary, number=_hex(player.get("number")), border=_hex(player.get("border"))
    )


def recent_colors(session: Session, fixture: Fixture, side: Side) -> KitColors | None:
    """The shirt the team wore last this season at home (or away) among the stored lineups, for
    a match whose lineup has no colour. Read only: the stored record is not changed."""
    team_id = fixture.home_team_id if side == "home" else fixture.away_team_id
    team = session.scalar(
        text(f"""
        SELECT b.value -> 'team'
        FROM fixtures f
        JOIN fixture_details d ON d.fixture_id = f.id
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE jsonb_typeof(d.lineups) WHEN 'array' THEN d.lineups ELSE '[]'::jsonb END
        ) b
        WHERE f.season = :season AND f.{side}_team_id = :team
          AND b.value -> 'team' ->> 'id' = CAST(:team AS text)
          AND b.value -> 'team' -> 'colors' -> 'player' ->> 'primary' ~ '^ *#*[0-9a-fA-F]{{6}} *$'
        ORDER BY f.kickoff_at DESC, f.id DESC LIMIT 1
        """),
        {"season": fixture.season, "team": team_id},
    )
    return _colors(team) if team else None


# A lineup without the coach's id (provider gave none, 2026-12-18: 124 of 1,851 team blocks,
# mostly Copa del Rey) borrows the coach of the same team's nearest other lineup within this
# many days.
NEARBY_COACH_DAYS = 14
TEAM_PAGE_BEFORE = timedelta(days=2)


def nearby_coaches(
    session: Session, fixture: Fixture, team_id: int, name: str
) -> set[int]:
    """Ids of the coaches in the same team's other stored lineups within NEARBY_COACH_DAYS
    whose name can be the same person (`same_coach_name`: never by surname alone), for a
    lineup that names the coach without an id. One id: that coach; more: nobody can be told
    apart ('J. Smith': John and James, Codex N3). Read only."""
    if fixture.kickoff_at is None or not name:
        return set()
    rows = session.execute(
        text("""
        SELECT (b.value -> 'coach' ->> 'id')::int, b.value -> 'coach' ->> 'name'
        FROM fixtures f
        JOIN fixture_details d ON d.fixture_id = f.id
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE jsonb_typeof(d.lineups) WHEN 'array' THEN d.lineups ELSE '[]'::jsonb END
        ) b
        WHERE f.id <> :fixture AND :team IN (f.home_team_id, f.away_team_id)
          AND f.kickoff_at BETWEEN :kickoff - make_interval(days => :days)
                               AND :kickoff + make_interval(days => :days)
          AND b.value -> 'team' ->> 'id' = CAST(:team AS text)
          AND b.value -> 'coach' ->> 'id' ~ '^[0-9]{1,9}$'
          AND (b.value -> 'coach' ->> 'id')::int > 0
          AND coalesce(b.value -> 'coach' ->> 'name', '') <> ''
        ORDER BY abs(extract(epoch FROM f.kickoff_at - :kickoff)), f.id
        """),
        {"fixture": fixture.id, "team": team_id, "kickoff": fixture.kickoff_at,
         "days": NEARBY_COACH_DAYS},
    ).all()
    return {cid for cid, cname in rows if same_coach_name(name, _name(cname))}


def stored_coach_words(session: Session) -> list[tuple[int, list[str]]]:
    """(id, words of the provider name) of every Korean name kept by id, read once per run."""
    return [
        (coach_id, name_words(stored))
        for coach_id, stored in session.execute(select(CoachNameKo.coach_id, CoachNameKo.name_en))
    ]


def coach_id_by_name(
    session: Session, name: str, stored: list[tuple[int, list[str]]] | None = None
) -> int | None:
    """The coach id of a stored Korean name for a lineup that gives only the coach's name (some
    teams' lineups never carry the id): the provider name with the same first and last word
    and no clashing middle name, accents ignored ('René Wagner' = 'Rene Wagner', 'Jens Berthel
    Askou' = 'Jens Askou'), when only one coach has it. An initial is never enough here: no
    team or date backs it (Codex N3)."""
    words = name_words(name)
    if len(words) < 2 or len(words[0]) < 2:
        return None
    if stored is None:
        stored = stored_coach_words(session)
    ids = {
        coach_id
        for coach_id, w in stored
        if len(w) >= 2 and len(w[0]) >= 2 and same_coach_name(" ".join(words), " ".join(w),
                                                               initials=False)
    }
    return ids.pop() if len(ids) == 1 else None


def idless_coach_id(
    session: Session, fixture: Fixture, team_id: int, name: str | None,
    stored: list[tuple[int, list[str]]] | None = None,
) -> int | None:
    """The id of a lineup coach named without an id: the same person in a nearby lineup of
    the same team, else the one stored Korean name of that provider name. None: not known by
    id (a lineup without the coach's name goes to `coach_around` instead)."""
    if not name:
        return None
    near = nearby_coaches(session, fixture, team_id, name)
    if len(near) == 1:
        return near.pop()
    if near:
        # Several coaches of the team fit: the lookup over all stored names would only pick
        # the one that happens to have a Korean name (Codex N3, third review).
        return None
    return coach_id_by_name(session, name, stored)


@dataclass(frozen=True)
class NamedCoach:
    coach_id: int | None
    name: str


def _same_coach(a: NamedCoach, b: NamedCoach) -> bool:
    """One person: the same id, or the same full name. An initial never tells here, not even
    the same one twice ('J. Smith' 101 and 'J. Smith' 202 may be two people), and with two ids
    a middle name left out does not either (Codex N4 and N13, 2026-12-24)."""
    if a.coach_id is not None and a.coach_id == b.coach_id:
        return True
    x, y = name_words(a.name), name_words(b.name)
    if min(len(x), len(y)) < 2 or min(len(x[0]), len(y[0])) < 2:
        return False
    if a.coach_id is not None and b.coach_id is not None:
        return x == y
    return same_coach_name(a.name, b.name, initials=False)


def _page_covers(page: TeamCoach, kickoff: datetime) -> bool:
    """The team page speaks for the match: read no earlier than two days before it (it is read
    daily) and not of a coach who came after it. Without a start date only a page read near the
    match does."""
    if page.synced_at < kickoff - TEAM_PAGE_BEFORE:
        return False
    if page.since is None:
        return page.synced_at <= kickoff + timedelta(days=NEARBY_COACH_DAYS)
    return page.since <= kickoff.date()


def absent_coach(
    before: NamedCoach | None, after: NamedCoach | None, current: NamedCoach | None
) -> NamedCoach | None:
    """The coach of a lineup the provider gave no coach for (user decision 2026-12-24,
    replacing 2026-12-18's '-'): the coach of the team's lineup before it, when the lineup
    after it - or, while there is none, the team page - names the same person. Otherwise None:
    one side alone cannot tell a change of coach. Measured 2026-12-24 on the
    stored lineups that name their coach: 934 of 937 right."""
    other = after or current
    if before is None or other is None or not _same_coach(before, other):
        return None
    return before


def coach_around(session: Session, fixture: Fixture, team_id: int) -> NamedCoach | None:
    """`absent_coach` from the team's nearest lineups naming a coach within NEARBY_COACH_DAYS
    before and after the match, and its team page. Read only: the stored record stays."""
    if fixture.kickoff_at is None:
        return None
    rows = session.execute(
        text("""
        SELECT DISTINCT ON (f.kickoff_at > :kickoff) f.kickoff_at > :kickoff,
               b.value -> 'coach' -> 'id', b.value -> 'coach' ->> 'name'
        FROM fixtures f
        JOIN fixture_details d ON d.fixture_id = f.id
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE jsonb_typeof(d.lineups) WHEN 'array' THEN d.lineups ELSE '[]'::jsonb END
        ) WITH ORDINALITY b
        WHERE f.id <> :fixture AND :team IN (f.home_team_id, f.away_team_id)
          AND f.kickoff_at BETWEEN :kickoff - make_interval(days => :days)
                               AND :kickoff + make_interval(days => :days)
          AND f.kickoff_at <> :kickoff
          AND b.value -> 'team' ->> 'id' = CAST(:team AS text)
          AND btrim(coalesce(b.value -> 'coach' ->> 'name', '')) <> ''
        ORDER BY f.kickoff_at > :kickoff, abs(extract(epoch FROM f.kickoff_at - :kickoff)), f.id,
                 b.ordinality
        """),
        {"fixture": fixture.id, "team": team_id, "kickoff": fixture.kickoff_at,
         "days": NEARBY_COACH_DAYS},
    ).all()
    near = {later: _named_coach(cid, name) for later, cid, name in rows}
    if near.get(False) is None:
        return None
    page = session.get(TeamCoach, team_id)
    current = (_named_coach(page.coach_id, page.name)
               if page and _page_covers(page, fixture.kickoff_at) else None)
    return absent_coach(near[False], near.get(True), current)


def _named_coach(coach_id: Any, name: Any) -> NamedCoach | None:
    shown = _name(name)
    return NamedCoach(provider_id(coach_id), shown) if shown else None


@dataclass(frozen=True)
class LineupCoach:
    """A lineup's coach: the id the lineup gave, the id found for a name given without one
    (or for a lineup given without a coach, `coach_around`), and the provider name."""

    given_id: int | None
    found_id: int | None
    name: str | None
    team: str | None = None  # the lineup's team name, for the AI prompt


def lineup_coaches(
    session: Session, fixture: Fixture, blocks: list[dict[str, Any]],
    stored: list[tuple[int, list[str]]] | None = None,
) -> dict[str, LineupCoach]:
    """side -> the lineup's coach. A lineup with neither id nor name has the coach of the
    matches around it when they agree (`coach_around`), else none (shown '-')."""
    found: dict[str, LineupCoach] = {}
    for block in blocks:
        team_id = provider_id((block.get("team") or {}).get("id"))
        side = _side(fixture, team_id)
        coach = block.get("coach") or {}
        coach_id, name = provider_id(coach.get("id")), _name(coach.get("name"))
        if side is None or team_id is None:
            continue
        team = _name(block["team"].get("name"))
        if coach_id is None and not name:
            around = coach_around(session, fixture, team_id)
            if around is not None:
                known_id = around.coach_id or coach_id_by_name(session, around.name, stored)
                found[side] = LineupCoach(None, known_id, around.name, team)
            continue
        found_id = None if coach_id is not None else idless_coach_id(
            session, fixture, team_id, name, stored)
        found[side] = LineupCoach(coach_id, found_id, name, team)
    return found


def shown_lineup_coaches(
    session: Session, fixture: Fixture, blocks: list[dict[str, Any]],
    stored: list[tuple[int, list[str]]] | None = None,
) -> dict[str, LineupCoach]:
    """`lineup_coaches` of the sides the match screen shows: a lineup with a starting XI
    (`_lineups`; the caller keeps to fetched details of active competitions, as the match
    page does). The AI targets use it so they never ask for a coach no screen shows (Codex
    N4, third review)."""
    sides = {t.side for t in _lineups(fixture, blocks)}
    return {side: c for side, c in lineup_coaches(session, fixture, blocks, stored).items()
            if side in sides}


def coach_korean(session: Session, coaches: dict[str, LineupCoach]) -> dict[str, str | None]:
    """side -> the best Korean name of the coach (by id, and for a name given without an id
    also by name; `shown_coach_name`), None when none is stored. The screens and the AI
    targets (`app.sync.name_ko.coach_targets`) both judge by this (Codex N4)."""
    by_id = coach_rows(session, [c.given_id or c.found_id for c in coaches.values()])
    korean: dict[str, str | None] = {}
    for side, c in coaches.items():
        cid = c.given_id or c.found_id
        by_name = coach_name_by_name(session, c.name) if c.given_id is None else None
        korean[side] = shown_coach_name(by_id.get(cid) if cid else None, by_name)
    return korean


def coach_display(session: Session, coaches: dict[str, LineupCoach]) -> dict[str, str | None]:
    """side -> the name to show: the Korean name, else the provider name."""
    korean = coach_korean(session, coaches)
    return {side: korean[side] or c.name for side, c in coaches.items()}


def _lineups(fixture: Fixture, blocks: list[dict[str, Any]]) -> list[TeamLineup]:
    lineups: list[TeamLineup] = []
    for block in blocks:
        side = _side(fixture, (block.get("team") or {}).get("id"))
        start = _players(block.get("startXI") or [])
        if side is None or not start:
            continue
        lineups.append(
            TeamLineup(
                side=side,
                formation=block.get("formation"),
                coach=_name((block.get("coach") or {}).get("name")),
                colors=_colors(block.get("team") or {}),
                start_xi=start,
                substitutes=_players(block.get("substitutes") or []),
            )
        )
    return sorted(lineups, key=lambda lineup: lineup.side != "home")


def _ratings(fixture: Fixture, blocks: list[dict[str, Any]]) -> list[PlayerRating]:
    ratings: list[PlayerRating] = []
    for block in blocks:
        side = _side(fixture, (block.get("team") or {}).get("id"))
        if side is None:
            continue
        for entry in block.get("players") or []:
            player = entry.get("player") or {}
            stats = (entry.get("statistics") or [{}])[0] or {}
            games = stats.get("games") or {}
            goals = stats.get("goals") or {}
            cards = stats.get("cards") or {}
            rating, _ = _number(games.get("rating"))
            # Unused substitutes come with minutes 0 and rating "0": a placeholder, not a
            # rating. Players without minutes did not play and are left out.
            if not rating:
                rating = None
            name = _name(player.get("name"))
            if name is None or (rating is None and not games.get("minutes")):
                continue
            ratings.append(
                PlayerRating(
                    player_id=provider_id(player.get("id")),
                    name=name,
                    photo_url=player_image(player.get("id")),
                    side=side,
                    rating=rating,
                    minutes=_int(games.get("minutes")),
                    goals=_int(goals.get("total")) or 0,
                    assists=_int(goals.get("assists")) or 0,
                    yellow_cards=_int(cards.get("yellow")) or 0,
                    red_cards=_int(cards.get("red")) or 0,
                    captain=games.get("captain") is True,
                )
            )
    return sorted(ratings, key=lambda p: (p.rating is None, -(p.rating or 0), p.name))


def _empty_status(fixture: Fixture, fetched: bool, failed: bool) -> BlockStatus:
    # Before kickoff nothing is read, so an old failure (e.g. from a match that was live
    # before a postponement) is not offered as retryable.
    if not fetched and failed and fixture.status not in BEFORE_KICKOFF:
        return "unavailable"
    if fixture.status in BEFORE_KICKOFF:
        return "not_yet"
    return "not_provided"


def _prematch_lineup_status(
    fixture: Fixture, row: FixtureDetail | None, empty: BlockStatus
) -> BlockStatus:
    """Before kickoff a failed pre-kickoff check with nothing stored reads as a failure
    (Figma 838:19030 '조회 실패'); otherwise the lineup is not out yet."""
    if (
        fixture.status == "scheduled"
        and row is not None
        and row.fetched_status == "scheduled"
        and row.last_failed_at is not None
        and row.last_failed_at >= fixture.kickoff_at - PREMATCH_SPAN
    ):
        return "unavailable"
    return empty


def _korean_player(player, korean: dict[int, str]):
    name = korean.get(player.player_id) if player.player_id else None
    return player.model_copy(update={"name": name}) if name else player


def read_records(session: Session, fixture: Fixture) -> tuple[MatchRecords, datetime | None]:
    row = session.get(FixtureDetail, fixture.id)
    fetched = row is not None and row.fetched_at is not None
    full_fetched = fetched and row.fetched_status not in (None, "scheduled")
    failed = (row is not None and row.last_failed_at is not None
              and (fixture.status in BEFORE_KICKOFF or row.fetched_status != "scheduled"))
    empty = _empty_status(fixture, full_fetched, failed)

    rows = shown_events(fixture, list(session.scalars(
        select(FixtureEvent)
        .where(FixtureEvent.fixture_id == fixture.id)
        .order_by(FixtureEvent.seq)
    )))
    stats = _statistics(fixture, row.statistics or []) if fetched else []
    lineups = _lineups(fixture, row.lineups or []) if fetched else []
    ratings = _ratings(fixture, row.players or []) if fetched else []
    coaches = coach_display(session, lineup_coaches(session, fixture, row.lineups or [])
                            ) if lineups else {}
    lineups = [
        with_match_facts(
            fixture, t, row.players or [], rows, final=row.fetched_status == fixture.status
        ).model_copy(update={
            "coach": coaches.get(t.side) or t.coach,
            "colors": t.colors or recent_colors(session, fixture, t.side),
        })
        for t in lineups
    ]
    # Korean names by provider id (⑥): a player without a shown Korean name keeps the
    # provider name; a timeline row without an id (provider gave none) too.
    korean = player_names_ko(session, [
        *(e.player_id for e in rows), *(e.assist_id for e in rows),
        *(p.player_id for t in lineups for p in (*t.start_xi, *t.substitutes)),
        *(p.player_id for p in ratings),
    ])
    lineups = [
        t.model_copy(update={
            "start_xi": [_korean_player(p, korean) for p in t.start_xi],
            "substitutes": [_korean_player(p, korean) for p in t.substitutes],
        })
        for t in lineups
    ]
    ratings = [_korean_player(p, korean) for p in ratings]
    events = [
        MatchEvent(
            elapsed=e.elapsed,
            extra=e.extra,
            side=_side(fixture, e.team_id),
            type=EVENT_TYPES.get(e.type.casefold(), "other"),
            detail=e.detail,
            player=korean.get(e.player_id) or _name(e.player_name),
            assist=korean.get(e.assist_id) or _name(e.assist_name),
            shootout=in_shootout(e),
        )
        for e in rows
    ]
    if events or (fixture.status == "live" and full_fetched):
        # A live match without events yet has an empty but valid timeline.
        events_block = EventsBlock(status="available", data=events)
    else:
        events_block = EventsBlock(status=empty, data=None)

    has_rating = any(p.rating is not None for p in ratings)
    records = MatchRecords(
        events=events_block,
        statistics=StatisticsBlock(status="available", data=stats)
        if stats
        else StatisticsBlock(status=empty, data=None),
        lineups=LineupsBlock(
            status="available", data=lineups,
            refresh_failed=(failed and fixture.status == "scheduled"
                            and _prematch_lineup_status(fixture, row, empty) == "unavailable"),
        )
        if lineups
        else LineupsBlock(status=_prematch_lineup_status(fixture, row, empty), data=None),
        players=PlayersBlock(status="available", data=ratings)
        if has_rating
        else PlayersBlock(status=empty, data=None),
    )
    return records, row.fetched_at if row else None
