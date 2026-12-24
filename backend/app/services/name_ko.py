"""Korean player and team names (chat 01, guide §3.2 ⑥, user decision 2026-12-10).

Step 1 of the pipeline: every player a screen may show gets the provider's full name and
birth date from /players/profiles (the lineups give "A. Jashari", the profile "Ardon
Jashari"), so Wikidata and the AI transliteration work from the full name.

Players are taken in three tiers, the same units as the three AI rounds:
  1 squads and player rankings
  2 lineups, ratings and timelines of five-league and UEFA matches
  3 lineups, ratings and timelines of the other competitions (domestic cups) and transfers
Matches of every season count: the match page opens any fixture of an active competition
(Codex 2026-12-12: last season's lineups and this season's timelines were left out).
A player is asked when it is missing from `players`, or when its first name or birth date is
missing and its profile was not read for names yet (`profile_checked_at` before NAMES_FROM:
the nationality lookup of chat 08 read the profile but kept the nationality only until this
change; `recheck`: asked whatever the time, e.g. for profiles that the server's older code
read after NAMES_FROM).

Step 2 (`wikidata_targets`, `save_wikidata_name`): the Korean label of each player's Wikidata
item, found by the photo match or by birth date and name.

Step 3 (`ai_targets`, `save_ai_name`): Gemini transliteration of the players still without one.
"""

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.name_ko import SHOWN_STATUSES, PlayerName, TeamNameKo
from app.models.reference import Competition
from app.models.standings import Player, PlayerSeasonStat
from app.seed.competitions import LEAGUE_IDS
from app.services.player_photos import PlayerNames, clean_alias
from app.services.standings import (
    GOALKEEPER,
    STANDINGS_IDS,
    IncompleteData,
    read_saves,
    shown_list,
)

# Profiles read before this time kept the nationality only (chat 08).
NAMES_FROM = datetime(2026, 12, 10, tzinfo=UTC)
UEFA_IDS = (2, 3, 848)
MAIN_COMPETITIONS = (*LEAGUE_IDS, *UEFA_IDS)
TIERS = (1, 2, 3)

# This season's fixtures (team targets keep this scope; teams are unchanged by ⑥'s final policy).
_CURRENT_FIXTURES = """
    SELECT f.id FROM fixtures f
    JOIN competition_seasons c
      ON c.competition_id = f.competition_id AND c.season = f.season AND c.is_current
    WHERE {where}
"""
# Every fixture the match page opens (routes/matches.py `_fixture`: an active competition).
_SHOWN_FIXTURES = """
    SELECT f.id FROM fixtures f
    JOIN competitions c ON c.id = f.competition_id AND c.active
    WHERE {where}
"""
# (id, name) of everyone in the lineups, ratings and timeline of the given fixtures.
_MATCH_PLAYERS = """
    SELECT (e->'player'->>'id')::int, e->'player'->>'name' FROM fixture_details d,
        jsonb_array_elements(coalesce(d.lineups, '[]'::jsonb)) t,
        jsonb_array_elements(coalesce(t->'startXI', '[]'::jsonb)
                             || coalesce(t->'substitutes', '[]'::jsonb)) e
        WHERE d.fixture_id IN ({fixtures}) AND e->'player'->>'id' ~ '^[0-9]+$'
    UNION ALL
    SELECT (e->'player'->>'id')::int, e->'player'->>'name' FROM fixture_details d,
        jsonb_array_elements(coalesce(d.players, '[]'::jsonb)) t,
        jsonb_array_elements(coalesce(t->'players', '[]'::jsonb)) e
        WHERE d.fixture_id IN ({fixtures}) AND e->'player'->>'id' ~ '^[0-9]+$'
    UNION ALL
    SELECT player_id, player_name FROM fixture_events
        WHERE fixture_id IN ({fixtures}) AND player_id IS NOT NULL
    UNION ALL
    SELECT assist_id, assist_name FROM fixture_events
        WHERE fixture_id IN ({fixtures}) AND assist_id IS NOT NULL
"""


@dataclass(frozen=True)
class ProfileTarget:
    player_id: int
    tier: int
    # A name from the lineup or transfer, stored when the provider has no profile.
    fallback_name: str | None
    in_players: bool


def _match_players(session: Session, main: bool) -> dict[int, str | None]:
    ids = ", ".join(str(i) for i in MAIN_COMPETITIONS)
    where = f"f.competition_id {'IN' if main else 'NOT IN'} ({ids})"
    fixtures = _SHOWN_FIXTURES.format(where=where)
    names: dict[int, str | None] = {}
    for player_id, name in session.execute(text(_MATCH_PLAYERS.format(fixtures=fixtures))):
        if names.get(player_id) is None:
            names[player_id] = name
    return names


def shown_players(session: Session) -> dict[int, tuple[int, str | None]]:
    """player id -> (tier, a provider name) of every player a screen may show."""
    shown: dict[int, tuple[int, str | None]] = {}
    for (player_id,) in session.execute(text(
        "SELECT player_id FROM squad_members UNION SELECT player_id FROM player_rankings"
    )):
        shown[player_id] = (1, None)
    # The saves ranking is counted from the season lines, not `player_rankings` (Codex
    # 2026-12-12): the keepers each league and season shows.
    for league, season in session.execute(
        select(PlayerSeasonStat.competition_id, PlayerSeasonStat.season).distinct()
        .join(Competition, Competition.id == PlayerSeasonStat.competition_id)
        .where(PlayerSeasonStat.position == GOALKEEPER, Competition.active,
               PlayerSeasonStat.competition_id.in_(STANDINGS_IDS))
    ):
        for entry in shown_list(read_saves(session, league, season).items):
            shown.setdefault(entry.player.id, (1, entry.player.name))
    for player_id, name in _match_players(session, main=True).items():
        shown.setdefault(player_id, (2, name))
    third = _match_players(session, main=False)
    for player_id, name in session.execute(text(
        "SELECT player_id, min(player_name) FROM transfers GROUP BY player_id"
    )):
        if third.get(player_id) is None:
            third[player_id] = name
    for player_id, name in third.items():
        shown.setdefault(player_id, (3, name))
    return shown


def profile_targets(
    session: Session, tiers: Iterable[int] = TIERS, player: int | None = None,
    recheck: bool = False, *, without_name_row: bool = False,
) -> list[ProfileTarget]:
    """Players to ask, tier by tier and by id within a tier."""
    wanted = set(tiers)
    shown = shown_players(session)
    if player is not None:
        shown = {player: shown.get(player, (1, None))}
    if without_name_row:
        named = set(session.scalars(text(
            "SELECT player_id FROM player_names WHERE player_id = ANY(:ids)"
        ), {"ids": list(shown)}))
        shown = {player_id: data for player_id, data in shown.items() if player_id not in named}
    if not shown:
        return []
    stored = {
        row[0]: row[1:]
        for row in session.execute(text(
            "SELECT id, firstname, birth_date, profile_checked_at FROM players"
            " WHERE id = ANY(:ids)"
        ), {"ids": list(shown)})
    }
    targets: list[ProfileTarget] = []
    for player_id, (tier, name) in shown.items():
        # The lineups hold id 0 for a player the provider does not know (2026-12-10).
        if tier not in wanted or player_id <= 0:
            continue
        row = stored.get(player_id)
        if row is not None:
            firstname, birth, checked = row
            if firstname is not None and birth is not None:
                continue
            if not recheck and checked is not None and checked >= NAMES_FROM:
                continue
        targets.append(ProfileTarget(player_id, tier, name, row is not None))
    return sorted(targets, key=lambda t: (t.tier, t.player_id))


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _birth(value: Any) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def parse_profile(response: Any, player_id: int) -> dict[str, Any] | None:
    """The requested player's identity (None = the provider has no profile, a normal answer).
    An answer for another player is refused, so the player is asked again."""
    if not isinstance(response, list):
        raise IncompleteData("profiles: no response list")
    if not response:
        return None
    for entry in response:
        player = (entry or {}).get("player") or {}
        if player.get("id") == player_id:
            return {
                "name": _text(player.get("name")),
                "firstname": _text(player.get("firstname")),
                "lastname": _text(player.get("lastname")),
                "birth_date": _birth((player.get("birth") or {}).get("date")),
                "nationality": _text(player.get("nationality")),
                "photo_url": _text(player.get("photo")),
            }
    raise IncompleteData(f"profiles: answer without player {player_id}")


def save_profile(
    session: Session, target: ProfileTarget, profile: dict[str, Any] | None, now: datetime
) -> bool:
    """Store one answer and mark the player as read for names. A stored value is never
    replaced (the league lists stay the source); only missing ones are filled. A player new to
    `players` is added with the profile, or with the lineup / transfer name when the provider
    has none. Returns False when nothing could be stored (no name at all)."""
    profile = profile or {}
    player = session.get(Player, target.player_id)
    if player is None:
        name = profile.get("name") or target.fallback_name
        if not name:
            return False
        session.execute(
            insert(Player)
            .values(
                id=target.player_id,
                name=name,
                **{k: profile.get(k) for k in
                   ("firstname", "lastname", "birth_date", "nationality", "photo_url")},
                profile_checked_at=now,
                updated_at=now,
            )
            .on_conflict_do_nothing(index_elements=[Player.id])
        )
        return True
    for key in ("firstname", "lastname", "birth_date", "nationality", "photo_url"):
        if getattr(player, key) is None and profile.get(key) is not None:
            setattr(player, key, profile[key])
    player.profile_checked_at = now
    player.updated_at = now
    return True


# ------------------------------------------------- step 2: Wikidata Korean labels (2026-12-12)

_HANGUL = re.compile(r"[가-힣]")
_LATIN = re.compile(r"[A-Za-z]")


@dataclass(frozen=True)
class MatchTarget:
    player_id: int
    names: PlayerNames
    birth_date: date


def new_players(session: Session, since: datetime) -> set[int]:
    """Shown players without a Korean name row whose profile was read since `since`, or never
    read because another job had stored it whole (birth date and first name: the profile job
    skips them; 64 of the 192 new players on 2026-12-13): the new ones of the daily run (an
    older player read without a row was already tried)."""
    shown = [i for i in shown_players(session) if i > 0]
    return set(session.scalars(text("""
        SELECT p.id FROM players p
        WHERE p.id = ANY(:ids)
          AND (p.profile_checked_at >= :since
               OR (p.profile_checked_at IS NULL AND p.firstname IS NOT NULL
                   AND p.birth_date IS NOT NULL))
          AND NOT EXISTS (SELECT 1 FROM player_names n WHERE n.player_id = p.id)
    """), {"ids": shown, "since": since}))


def wikidata_targets(
    session: Session, only: set[int] | None = None,
) -> tuple[dict[int, str], list[MatchTarget]]:
    """Shown players (or `only` these) with a Wikidata item (from the photo match or an
    earlier run of this step), and those without one that have a birth date to be matched by
    (birth date and name, `match_player` — the photo job's rule, never relaxed)."""
    shown = (sorted(only) if only is not None
             else [i for i in shown_players(session) if i > 0])
    rows = session.execute(text("""
        SELECT p.id, p.name, p.firstname, p.lastname, p.birth_date,
               coalesce(n.wikidata_qid, ph.wikidata_qid)
        FROM players p
        LEFT JOIN player_photos ph ON ph.player_id = p.id
            AND ph.status IN ('matched', 'no_photo')
        LEFT JOIN player_names n ON n.player_id = p.id
        WHERE p.id = ANY(:ids)
    """), {"ids": shown})
    items: dict[int, str] = {}
    to_match: list[MatchTarget] = []
    for player_id, name, first, last, birth, qid in rows:
        if qid:
            items[player_id] = qid
        elif birth is not None:
            to_match.append(MatchTarget(player_id, PlayerNames(name, first, last), birth))
    return items, sorted(to_match, key=lambda t: (t.birth_date, t.player_id))


def korean_label(label: str | None) -> str | None:
    """The item's Korean label without a bracketed note; None when it is not Korean."""
    if not label:
        return None
    cleaned = clean_alias(label)
    return cleaned if _HANGUL.search(cleaned) else None


def label_status(display_name: str, label: str) -> str:
    """'checked', or 'needs_review' when the label may not be the name the screens show: a
    legal full name for a one-word registered name ('Raphinha' -> '하파에우 지아스 벨롤리',
    found in the Gemini sample 2026-12-10), four or more words, or Latin letters left in it."""
    words = label.split()
    shown = [w for w in display_name.replace(".", ". ").split() if not w.endswith(".")]
    mononym = len(shown) == 1 and "." not in display_name
    if (mononym and len(words) >= 2) or len(words) >= 4 or _LATIN.search(label):
        return "needs_review"
    return "checked"


# A stored name a job may replace: not locked and not the operator's.
_REPLACEABLE = and_(PlayerName.locked.is_not(True), PlayerName.source != "operator")


def save_wikidata_name(
    session: Session, player_id: int, name_en: str, qid: str, label: str, now: datetime,
    firstname: str | None = None,
) -> bool:
    """Store a Wikidata label. An operator's or a locked name is never replaced; an AI name
    gives way (operator > Wikidata > AI). Returns False when the stored name was kept. The
    rule sits in the write itself, so a name locked between a read and this write is kept too
    (Codex 2026-12-12)."""
    name_ko = _registered_name(name_en, label, firstname)
    if name_ko is None:
        return False
    corrected = name_ko != label
    values = {
        "name_en": name_en, "name_ko": name_ko, "source": "wikidata",
        "status": "needs_review" if corrected else label_status(name_en, label),
        "wikidata_qid": qid,
        "confidence": None, "known_usage": None,
        "note": f"이니셜 교정(위키 라벨 '{label}')" if corrected else None, "ai_model": None,
        "prompt_version": None, "ai_round": None, "updated_at": now,
    }
    statement = insert(PlayerName).values(player_id=player_id, **values)
    written = session.execute(statement.on_conflict_do_update(
        index_elements=[PlayerName.player_id], set_=values,
        where=_REPLACEABLE,
    ).returning(PlayerName.player_id)).first()
    return written is not None


def remember_item(session: Session, player_id: int, name_en: str, qid: str,
                  now: datetime) -> None:
    """A matched item without a Korean label: kept only on a row that already exists (the AI
    step adds the row), so the next run asks the item's names again without matching. An
    operator's or a locked row is left as it is, checked in the write (Codex 2026-12-12)."""
    session.execute(
        update(PlayerName)
        .where(PlayerName.player_id == player_id, PlayerName.wikidata_qid.is_(None),
               _REPLACEABLE)
        .values(wikidata_qid=qid, updated_at=now)
    )


# ------------------------------------------- step 3: AI transliteration (Gemini, 2026-12-12)

# User decision 2026-12-10: Gemini first (Anthropic only if the quality falls short), in three
# rounds = the three tiers, the real cost reported after each round.
AI_MODEL = "gemini-4-neon"
AI_THINKING = "low"
PROMPT_VERSION = "2026-12-12.2"
# USD per million tokens of the Batch API (official price page, checked again by Codex
# 2026-12-12); thinking tokens are billed as output. Standard requests cost twice as much
# (round 1 was sent that way: $2.65 for 1,648 players).
PRICE_INPUT, PRICE_OUTPUT = 1.5, 7.5
# Answer bounds (Codex 검토 2026-12-12): a longer name is refused, not stored.
MAX_NAME_CHARS, MAX_NAME_WORDS = 25, 5
_INITIAL = re.compile(r"(^|\s)\w\.")
# A one-word registered name answered with this many syllables or more, even without a space
# ('알폰소페드라사'), may be the full name run together: refused when also long for the name.
MONONYM_REVIEW_SYLLABLES = 6
# ... and more syllables than this per letter of the name: the stored long one-word names read
# as they are have at most 0.67 ('Espigares', 'Stoichkov' 6/9), 'Pedraza' expanded has 1.0.
MONONYM_SYLLABLES_PER_LETTER = 0.8

AI_RULES = "\n".join((
    '너는 한국 축구 서비스의 선수 이름 표기 담당이다. 각 선수의 화면 '
    '표시용 한글 이름을 정한다.',
    '규칙:',
    '1. 한국 축구 중계·주요 언론에서 널리 쓰는 표기를 확실히 알고 '
    '있으면 그 표기를 쓰고 known_usage=true.',
    '2. 확실히 모르면 이름의 원어(국적·이름의 언어)를 기준으로 '
    '국립국어원 외래어 표기법에 맞춰 음역하고 '
    'known_usage=false. 국내 표기를 아는 척하지 않는다.',
    "3. 표시 이름은 '이름 성' 순서의 일반적인 호칭이다(예: "
    "'Bruno Miguel Borges Fernandes' → 통용 "
    '호칭 기준). 등록명이 한 단어(예: Rodri, Primo, '
    'Joselu)면 그 등록명만 음역한다.',
    '4. 한국·일본·중국 선수는 한국에서 쓰는 이름 순서와 표기를 '
    '따른다(예: 김민재, 구보 다케후사).',
    "5. 이름이 이니셜뿐이고(예: 'J. Foulkes') "
    'firstname이 없으면 본명을 추측하지 말고 등록명 그대로 읽는다: '
    "이니셜은 영어 알파벳 이름으로, 성은 원어 기준으로(예: 'J. Smith' → "
    "'제이 스미스', 'K. De Bruyne' → '케이 더브라위너').",
    '5-1. 발음 근거가 부족해도 ko=null로 두지 말고 등록명을 보존하는 '
    '가장 타당한 음역을 쓰고 confidence=low와 note로 표시한다.',
    '6. confidence: high(확실), medium(대체로 '
    '맞지만 다른 표기 가능), low(발음 판단이 불확실).',
    '7. ko는 한글과 띄어쓰기만 쓴다.',
    '8. note는 confidence가 high가 아니거나 다른 통용 '
    '표기가 있을 때만 짧게 쓰고, 그 밖에는 빈 문자열.',
    '입력의 id를 그대로 유지해 모두 답한다.',
))


class AiName(BaseModel):
    """One answer, strictly typed (Codex 검토 2026-12-12: '7' or true must not pass as an id
    or a flag)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    id: int
    ko: str | None
    confidence: Literal["high", "medium", "low"]
    known_usage: bool
    note: str


class AiAnswer(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    players: list[AiName]


def parse_ai_text(text_: str) -> AiAnswer:
    """The model's JSON. Batch answers came as a bare list in the 2026-12-12 test although
    the request carried the object schema: both shapes are read, every item is validated."""
    data = json.loads(text_)
    if isinstance(data, list):
        data = {"players": data}
    return AiAnswer.model_validate(data)


def ai_targets(session: Session) -> list[dict[str, Any]]:
    """Shown players without a Korean name row (initials-only names included since
    2026-12-12: they are read as given). The callers narrow them to the approved or new ones."""
    ids = [i for i in shown_players(session) if i > 0]
    rows = session.execute(text("""
        SELECT p.id, p.name, p.firstname, p.lastname, p.nationality, p.birth_date
        FROM players p
        WHERE p.id = ANY(:ids)
          AND NOT EXISTS (SELECT 1 FROM player_names n WHERE n.player_id = p.id)
        ORDER BY p.id
    """), {"ids": ids})
    return [
        {"id": r[0], "name": r[1], "firstname": r[2], "lastname": r[3],
         "nationality": r[4], "birth_date": r[5].isoformat() if r[5] else None}
        for r in rows
        # initials only: read as given since 2026-12-12 (rule 5), no longer left out
    ]


def last_seen_matches(session: Session, ids: Iterable[int]) -> dict[int, datetime]:
    """player id -> kickoff of the latest match whose page names the player (lineup or
    timeline), for the players that have one."""
    return {row[0]: row[1] for row in session.execute(text("""
        SELECT s.id, max(f.kickoff_at) FROM (
            SELECT d.fixture_id, (e.value->'player'->>'id')::int AS id
            FROM fixture_details d
            CROSS JOIN LATERAL jsonb_array_elements(
                CASE jsonb_typeof(d.lineups) WHEN 'array' THEN d.lineups ELSE '[]'::jsonb END) t
            CROSS JOIN LATERAL jsonb_array_elements(coalesce(t.value->'startXI', '[]'::jsonb)
                || coalesce(t.value->'substitutes', '[]'::jsonb)) e
            WHERE e.value->'player'->>'id' ~ '^[0-9]+$'
            UNION ALL SELECT fixture_id, player_id FROM fixture_events
            UNION ALL SELECT fixture_id, assist_id FROM fixture_events
        ) s
        JOIN fixtures f ON f.id = s.fixture_id
        JOIN competitions c ON c.id = f.competition_id AND c.active
        WHERE s.id = ANY(:ids) AND f.kickoff_at IS NOT NULL
        GROUP BY s.id
    """), {"ids": list(ids)})}


def add_missing_players(session: Session, now: datetime, only: set[int]) -> int:
    """A `players` row, from the name a screen shows, for each shown player of `only` without
    one (seen only in a lineup, a timeline or a transfer list), so a Korean name can be stored
    for it. The profile stays unread (`profile_checked_at` empty): the profile job still reads
    it. Returns the number added."""
    missing = [
        {"id": i, "name": name, "updated_at": now}
        for i, (_, name) in shown_players(session).items()
        if i > 0 and i in only and name and name.strip()
    ]
    if not missing:
        return 0
    added = session.execute(insert(Player).values(missing)
                            .on_conflict_do_nothing(index_elements=[Player.id])
                            .returning(Player.id)).all()
    return len(added)


def ai_prompt(players: list[dict[str, Any]]) -> str:
    return AI_RULES + "\n\n선수 목록(JSON):\n" + json.dumps(players, ensure_ascii=False)


def checked_answers(asked: Iterable[int], answer: AiAnswer) -> dict[int, AiName]:
    """Answers for asked players only, each answered once, with a Korean name of at most
    MAX_NAME_CHARS characters and MAX_NAME_WORDS words. A missing, refused or empty (ko=null)
    answer leaves the player without a row, so the next submission asks again (Codex
    2026-12-12: every shown player is shown in Korean, so no name is not a final answer)."""
    asked = set(asked)
    seen: dict[int, list[AiName]] = {}
    for item in answer.players:
        if item.id in asked:
            seen.setdefault(item.id, []).append(item)
    usable: dict[int, AiName] = {}
    for player_id, items in seen.items():
        if len(items) != 1:
            continue
        item = items[0]
        if item.ko is None:
            continue
        cleaned = " ".join(item.ko.split())
        if (not cleaned or not all(_HANGUL.match(ch) or ch == " " for ch in cleaned)
                or len(cleaned) > MAX_NAME_CHARS
                or len(cleaned.split()) > MAX_NAME_WORDS):
            continue
        usable[player_id] = item.model_copy(update={"ko": cleaned})
    return usable


def _mononym(display_name: str) -> bool:
    return len(display_name.split()) == 1 and not _INITIAL.search(display_name)


# English letter names: an initial is read as given, never expanded (user decision
# 2026-12-12: 'J. Smith' -> '제이 스미스').
LETTER_NAMES = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", (
    "에이", "비", "시", "디", "이", "에프", "지", "에이치", "아이", "제이", "케이", "엘", "엠",
    "엔", "오", "피", "큐", "아르", "에스", "티", "유", "브이", "더블유", "엑스", "와이", "제트",
), strict=True))
_LEADING_INITIALS = re.compile(r"^((?:[A-Z]\.\s*)+)")


def initials_kept(display_name: str, ko: str) -> bool:
    """For a name opening with initials ('J. Smith', 'J. P. Moore'), the Korean name opens
    with their letter names; any other name passes."""
    return read_initials(display_name, ko) == ko


def read_initials(display_name: str, ko: str) -> str | None:
    """`ko` with its leading words replaced by the letter names of the registered name's
    initials when it expanded them ('J. Smith' answered '존 스미스' -> '제이 스미스'); None when
    it cannot be read that way (no word left for the rest of the name). Codex 2026-12-12: a
    rule-breaking answer is corrected or refused, never shown as answered."""
    name = display_name.strip()
    found = _LEADING_INITIALS.match(name)
    if not found:
        return ko
    letters = re.findall(r"[A-Z]", found.group(1))
    words = ko.split()
    remaining = words[len(letters):]
    # a hyphenated surname may be written as two words ('Spencer-Adams' -> '스펜서 애덤스')
    if not remaining or len(remaining) > len(re.split(r"[\s-]+", name[found.end():].strip())):
        return None
    corrected = " ".join([LETTER_NAMES[x] for x in letters] + remaining)
    if len(corrected) > MAX_NAME_CHARS or len(words) > MAX_NAME_WORDS:
        return None
    return corrected


def _expanded_mononym(display_name: str, ko: str) -> bool:
    """A one-word registered name answered with more words, or as one word much longer than
    the name itself ('Pedraza' -> '알폰소페드라사': 7 syllables for 7 letters). A long name read
    as it is stays ('Stoichkov' -> '스토이치코프', 'Orobiogoikoetxea' -> 10 syllables)."""
    if len(ko.split()) > 1:
        return True
    syllables = len(ko.replace(" ", ""))
    letters = sum(ch.isalpha() for ch in display_name)
    return (syllables >= MONONYM_REVIEW_SYLLABLES
            and syllables > letters * MONONYM_SYLLABLES_PER_LETTER)


def _registered_name(display_name: str, ko: str, firstname: str | None) -> str | None:
    """Apply the registered-name rules before a name can be shown, regardless of its source."""
    if _mononym(display_name) and _expanded_mononym(display_name, ko):
        return None
    return ko if firstname else read_initials(display_name, ko)


def keep_rules(item: AiName, display_name: str, firstname: str | None = None) -> AiName | None:
    """The answer as it may be stored, or None when it breaks a registered-name rule past
    correction (Codex 2026-12-12: a rule-breaking answer is corrected or refused, never shown;
    every review name is shown since the final policy).

    - initials with no first name in the profile (a known first name may be used, rule 3):
      read as given; expanded initials are corrected (`read_initials`, confidence low, a note),
      or refused when no word is left for the rest of the name ('J. Smith' -> '스미스');
    - a one-word registered name answered with more words or with MONONYM_REVIEW_SYLLABLES
      syllables or more (rule 3, 'Pedraza' -> '알폰소 페드라사' / '알폰소페드라사'): refused.
    """
    ko = item.ko
    if ko is None:
        return None
    read = _registered_name(display_name, ko, firstname)
    if read is None:
        return None
    if read != ko:
        note = f"{item.note.strip()}; 이니셜 교정(답 '{ko}')".lstrip("; ")
        return item.model_copy(update={"ko": read, "confidence": "low", "note": note})
    return item


def ai_status(item: AiName) -> str:
    """A confident answer is shown as 'generated' (the Gemini sample of 2026-12-10: wrong 0,
    11 of the 12 doubtful answers were not 'high'); every other one waits as 'needs_review'
    (shown too since the final policy, listed for the review)."""
    return "generated" if item.confidence == "high" else "needs_review"


def save_ai_name(session: Session, player_id: int, name_en: str, item: AiName, tier: int,
                 now: datetime, firstname: str | None = None) -> str | None:
    """Store an AI answer for a player still without a row (an existing row is never
    replaced). Returns the stored status, None when a row was already there, or 'refused'
    when the answer breaks a registered-name rule (`keep_rules`; no row: asked again, and the
    collection counts it as missing)."""
    kept = keep_rules(item, name_en, firstname)
    if kept is None:
        return "refused"
    status = ai_status(kept)
    stored = session.execute(insert(PlayerName).values(
        player_id=player_id, name_en=name_en, name_ko=kept.ko, source="ai", status=status,
        locked=False, confidence=kept.confidence, known_usage=kept.known_usage,
        note=kept.note.strip() or None, ai_model=AI_MODEL, prompt_version=PROMPT_VERSION,
        ai_round=tier, updated_at=now,
    ).on_conflict_do_nothing(index_elements=[PlayerName.player_id])
     .returning(PlayerName.player_id)).first()
    return status if stored is not None else None


def ai_cost(usage: dict[str, int]) -> float:
    """Batch price of the given token counts (thinking billed as output)."""
    billed_output = usage.get("output", 0) + usage.get("thoughts", 0)
    return (usage.get("input", 0) * PRICE_INPUT + billed_output * PRICE_OUTPUT) / 1_000_000


# ------------------------------------------- team names (AI, round 3 — 2026-12-12)

MAX_TEAM_CHARS, MAX_TEAM_WORDS = 30, 6
# A team name token: Hangul, a number that belongs to the name (04, 1907), an upper-case
# acronym kept as is (AEK, CFR, PSV) or a youth mark (U21).
_TEAM_TOKEN = re.compile(r"[가-힣]+|\d+|[A-Z]{1,5}|U\d{2}")

TEAM_RULES = "\n".join((
    '너는 한국 축구 서비스의 팀 이름 표기 담당이다. 각 팀의 화면 '
    '표시용 한글 이름을 정한다.',
    '규칙:',
    '1. 한국 축구 중계·주요 언론에서 널리 쓰는 표기를 확실히 알고 '
    '있으면 그 표기를 쓰고 known_usage=true.',
    '2. 확실히 모르면 팀이 있는 나라 말의 발음을 기준으로 국립국어원 '
    '외래어 표기법에 맞춰 음역하고 known_usage=false.',
    "3. 제공사 이름이 줄임말이면(Sheffield Wed, Nott'm Forest) 정식 "
    '구단명 기준으로 쓴다.',
    '4. FC·AFC·CF·SC·SV 같은 법인 접두·접미어는 한국에서 붙여 부를 '
    '때만(FC 포르투) 남기고 보통은 뺀다(FC Augsburg → 아우크스부르크). '
    '구단명의 숫자(샬케 04)와 대문자 약칭(AEK, CFR)은 그대로 둔다.',
    '5. 2군·유소년 표시(II, B, U21)는 그대로 붙이고, 여자팀은 끝에 '
    '"여자"를 붙인다.',
    '6. 어느 팀인지 확실하지 않으면 ko=null, confidence=low.',
    '7. ko에는 한글·띄어쓰기·숫자와 대문자 약칭만 쓴다.',
    '8. confidence: high(확실), medium(대체로 맞음), low(추측).',
    '9. note는 confidence가 high가 아니거나 다른 표기가 널리 쓰일 '
    '때만 짧게 쓰고, 아니면 빈 문자열.',
    '각 팀의 id를 그대로 돌려준다.',
))


class TeamAnswer(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    teams: list[AiName]


def parse_team_text(text_: str) -> TeamAnswer:
    data = json.loads(text_)
    if isinstance(data, list):
        data = {"teams": data}
    return TeamAnswer.model_validate(data)


_TEAMS_SHOWN = """
    WITH cf AS ({fixtures}),
    ids AS (
        SELECT home_team_id AS id FROM fixtures WHERE id IN (SELECT id FROM cf)
        UNION SELECT away_team_id FROM fixtures WHERE id IN (SELECT id FROM cf)
        UNION SELECT counterpart_id FROM transfers WHERE counterpart_id IS NOT NULL
    )
    SELECT ids.id, COALESCE(t.name_en, (SELECT min(r.counterpart_name) FROM transfers r
                                         WHERE r.counterpart_id = ids.id)), t.country
    FROM ids LEFT JOIN teams t ON t.id = ids.id
    WHERE ids.id > 0 AND t.name_ko IS NULL
"""


def team_targets(session: Session) -> list[dict[str, Any]]:
    """Teams a screen may show (current fixtures, transfer clubs with an id) without a seeded
    Korean name and without a row yet, by id."""
    rows = session.execute(text(
        _TEAMS_SHOWN.format(fixtures=_CURRENT_FIXTURES.format(where="TRUE"))
        + " AND NOT EXISTS (SELECT 1 FROM team_names_ko n WHERE n.team_id = ids.id)"
        + " ORDER BY ids.id"
    ))
    return [{"id": r[0], "name": r[1], "country": r[2]} for r in rows if r[1]]


def team_prompt(teams: list[dict[str, Any]]) -> str:
    return TEAM_RULES + "\n\n팀 목록(JSON):\n" + json.dumps(teams, ensure_ascii=False)


def checked_team_answers(asked: Iterable[int], answer: TeamAnswer) -> dict[int, AiName]:
    """As `checked_answers`, with the team tokens and bounds."""
    asked = set(asked)
    seen: dict[int, list[AiName]] = {}
    for item in answer.teams:
        if item.id in asked:
            seen.setdefault(item.id, []).append(item)
    usable: dict[int, AiName] = {}
    for team_id, items in seen.items():
        if len(items) != 1:
            continue
        item = items[0]
        if item.ko is not None:
            words = item.ko.split()
            if (not words or len(words) > MAX_TEAM_WORDS
                    or len(" ".join(words)) > MAX_TEAM_CHARS
                    or not all(_TEAM_TOKEN.fullmatch(w) for w in words)
                    or not any(_HANGUL.search(w) for w in words)):
                continue
            item = item.model_copy(update={"ko": " ".join(words)})
        usable[team_id] = item
    return usable


def team_status(item: AiName) -> tuple[str, str]:
    if item.ko is None:
        return "none", "needs_review"
    return "ai", "generated" if item.confidence == "high" else "needs_review"


def save_team_name(session: Session, team_id: int, name_en: str, item: AiName, tier: int,
                   now: datetime) -> str | None:
    source, status = team_status(item)
    stored = session.execute(insert(TeamNameKo).values(
        team_id=team_id, name_en=name_en, name_ko=item.ko, source=source, status=status,
        locked=False, confidence=item.confidence, known_usage=item.known_usage,
        note=item.note.strip() or None, ai_model=AI_MODEL, prompt_version=PROMPT_VERSION,
        ai_round=tier, updated_at=now,
    ).on_conflict_do_nothing(index_elements=[TeamNameKo.team_id])
     .returning(TeamNameKo.team_id)).first()
    return status if stored is not None else None


# ------------------------------------------- display (2026-12-12)


# User decision 2026-12-12 (players only): every player shown on the site gets a Korean
# name — a name still to review is shown too (the list is reviewed before the deploy, later
# errors are fixed by id with `player_name_set`). Teams keep SHOWN_STATUSES.
PLAYER_SHOWN_STATUSES = (*SHOWN_STATUSES, "needs_review")


def player_names_ko(session: Session, ids: Iterable[int]) -> dict[int, str]:
    """player id -> Korean name to show (PLAYER_SHOWN_STATUSES)."""
    ids = sorted({i for i in ids if isinstance(i, int) and i > 0})
    if not ids:
        return {}
    return dict(session.execute(text(
        "SELECT player_id, name_ko FROM player_names"
        " WHERE player_id = ANY(:ids) AND name_ko IS NOT NULL AND status = ANY(:shown)"
    ), {"ids": ids, "shown": list(PLAYER_SHOWN_STATUSES)}).all())


def team_names_ko(session: Session, ids: Iterable[int]) -> dict[int, str]:
    """team id -> Korean name to show: the seeded name, else a shown AI name."""
    ids = sorted({i for i in ids if isinstance(i, int) and i > 0})
    if not ids:
        return {}
    return dict(session.execute(text("""
        SELECT i.id, COALESCE(t.name_ko, n.name_ko)
        FROM unnest(CAST(:ids AS int[])) AS i(id)
        LEFT JOIN teams t ON t.id = i.id
        LEFT JOIN team_names_ko n ON n.team_id = i.id AND n.name_ko IS NOT NULL
             AND n.status = ANY(:shown)
        WHERE COALESCE(t.name_ko, n.name_ko) IS NOT NULL
    """), {"ids": ids, "shown": list(SHOWN_STATUSES)}).all())
