"""Korean coach names (04 lineup stage 2, 2026-12-17), shared by the match detail and the team
page. By provider coach id (`coach_names_ko`), and by provider name for coaches the provider
gives without an id (`coach_names_by_name`, 0035). A coach without one keeps the provider's
name. Order of trust: operator > confirmed Wikidata item > AI > original. AI names come from
the daily Gemini run (`app.sync.name_ko`, 2026-12-18) and never replace a stored row.
"""

import json
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from html import unescape
from typing import Any

from sqlalchemy import or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.lineup_records import CoachNameByName, CoachNameKo
from app.services.name_ko import (
    AI_MODEL,
    MAX_NAME_CHARS,
    MAX_NAME_WORDS,
    PROMPT_VERSION,
    AiAnswer,
    AiName,
)


def coach_names_ko(session: Session, ids: Iterable[int | None]) -> dict[int, str]:
    wanted = sorted({i for i in ids if i is not None and i > 0})
    if not wanted:
        return {}
    return dict(
        session.execute(
            select(CoachNameKo.coach_id, CoachNameKo.name_ko).where(
                CoachNameKo.coach_id.in_(wanted)
            )
        ).all()
    )


# Rank of a stored name's source: a lower one wins between the names of one coach.
SOURCE_RANK = {"operator": 0, "wikidata": 1, "ai": 2}
# A display name: Hangul syllables in words separated by one space, nothing else (Codex N1
# 2026-12-18: 'korean_label' passes any text holding one syllable).
_HANGUL_NAME = re.compile(r"[가-힣]+(?: [가-힣]+)*")


def hangul_name(value: str | None) -> str | None:
    """The name with its spaces tidied when it is Hangul syllables and spaces only, else None."""
    tidy = " ".join((value or "").split())
    return tidy if _HANGUL_NAME.fullmatch(tidy) else None


def coach_rows(session: Session, ids: Iterable[int | None]) -> dict[int, tuple[str, str]]:
    """id -> (Korean name, source)."""
    wanted = sorted({i for i in ids if i is not None and i > 0})
    if not wanted:
        return {}
    return {
        coach_id: (name_ko, source)
        for coach_id, name_ko, source in session.execute(
            select(CoachNameKo.coach_id, CoachNameKo.name_ko, CoachNameKo.source).where(
                CoachNameKo.coach_id.in_(wanted)
            )
        )
    }


def name_words(name: str) -> list[str]:
    """Letter words of a provider name in any script, accents and case ignored ('René' ->
    'rene', 'Иван' -> 'иван'); digits and signs split words and are dropped."""
    plain = "".join(
        c for c in unicodedata.normalize("NFKD", name.casefold()) if not unicodedata.combining(c)
    )
    return re.findall(r"[^\W\d_]+", plain)


def same_coach_name(a: str | None, b: str | None, *, initials: bool = True) -> bool:
    """Whether two provider spellings can name the same person: the same words; or the same
    first and last word without clashing middle names ('Jens Berthel Askou' = 'Jens Askou',
    'Alex Peter Smith' is not 'Alex John Smith'); or, with `initials`, an initial standing for
    the other's first word ('J. Smith' = 'John Smith'). A surname alone never does (Codex N3).
    Callers still refuse a spelling that fits more than one coach."""
    x, y = name_words(a or ""), name_words(b or "")
    if not x or not y:
        return False
    if x == y:
        return True
    if len(x) < 2 or len(y) < 2 or x[-1] != y[-1]:
        return False
    if len(x) > 2 and len(y) > 2 and x[1:-1] != y[1:-1]:
        return False
    if x[0] == y[0]:
        return True
    if not initials:
        return False
    return (len(x[0]) == 1 and y[0].startswith(x[0])) or (len(y[0]) == 1 and x[0].startswith(y[0]))


def name_key(name: str) -> str:
    """Key of `coach_names_by_name`: the words of the name joined by one space."""
    return " ".join(name_words(name))


def coach_name_by_name(session: Session, name: str | None) -> tuple[str, str] | None:
    """(Korean name, source) kept for a provider name given without an id."""
    key = name_key(name or "")
    if not key:
        return None
    row = session.execute(
        select(CoachNameByName.name_ko, CoachNameByName.source).where(
            CoachNameByName.name_key == key
        )
    ).first()
    return (row[0], row[1]) if row else None


def shown_coach_name(
    by_id: tuple[str, str] | None, by_name: tuple[str, str] | None
) -> str | None:
    """The Korean name to show of the names one coach has: operator > wikidata > ai, the
    name kept by id on a tie (Codex N3: an operator's name by name beats an AI name by id)."""
    found = [n for n in (by_id, by_name) if n is not None]
    if not found:
        return None
    return min(found, key=lambda n: SOURCE_RANK.get(n[1], 9))[0]


@dataclass
class Coach:
    coach_id: int
    name: str
    teams: list[str] = field(default_factory=list)


def stored_coaches(session: Session) -> list[Coach]:
    """Every coach of a stored lineup or team page, with the teams they were seen with
    (latest first), unless a confirmed name is stored already."""
    rows = session.execute(
        text("""
        SELECT (b.value -> 'coach' ->> 'id')::int, b.value -> 'coach' ->> 'name',
               b.value -> 'team' ->> 'name', f.kickoff_at
        FROM fixture_details d JOIN fixtures f ON f.id = d.fixture_id
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE jsonb_typeof(d.lineups) WHEN 'array' THEN d.lineups ELSE '[]'::jsonb END) b
        WHERE jsonb_typeof(b.value -> 'coach' -> 'id') = 'number'
          AND b.value -> 'coach' ->> 'id' ~ '^[1-9][0-9]{0,8}$'
          AND b.value -> 'coach' ->> 'name' <> ''
        UNION ALL
        SELECT c.coach_id, c.name, t.name_en, c.synced_at
        FROM team_coaches c JOIN teams t ON t.id = c.team_id
        WHERE c.coach_id > 0 AND c.name <> ''
        ORDER BY 4 DESC
        """)
    )
    done = (
        set(session.scalars(text("SELECT coach_id FROM coach_names_ko")))
        if session.scalar(text("SELECT to_regclass('coach_names_ko')"))
        else set()
    )
    found: dict[int, Coach] = {}
    for coach_id, name, team, _ in rows:
        if coach_id in done:
            continue
        coach = found.setdefault(coach_id, Coach(coach_id, unescape(name).strip()))
        if team and team not in coach.teams:
            coach.teams.append(team)
    return list(found.values())


@dataclass(frozen=True)
class ConfirmedCoach:
    coach_id: int
    name_en: str
    name_ko: str
    source: str  # operator | wikidata
    wikidata_qid: str | None = None
    evidence: str | None = None


def save_confirmed(session: Session, coach: ConfirmedCoach, now: datetime) -> bool:
    """Store one confirmed name. False when an operator's spelling is kept over Wikidata: the
    write itself decides it, so one committed meanwhile by another session is kept too."""
    values = {
        "name_en": coach.name_en,
        "name_ko": coach.name_ko,
        "source": coach.source,
        "wikidata_qid": coach.wikidata_qid,
        "evidence": coach.evidence,
        "confirmed_at": now,
    }
    stored = session.execute(
        insert(CoachNameKo)
        .values(coach_id=coach.coach_id, **values)
        .on_conflict_do_update(
            index_elements=[CoachNameKo.coach_id],
            set_=values,
            where=or_(CoachNameKo.source != "operator", coach.source == "operator"),
        )
        .returning(CoachNameKo.coach_id)
    ).scalar_one_or_none()
    return stored is not None


def save_operator_by_name(session: Session, name_en: str, name_ko: str, now: datetime,
                          evidence: str | None = None) -> None:
    """The operator's name for a coach the provider gives without an id (replaces AI)."""
    key = name_key(name_en)
    ko = hangul_name(name_ko)
    if not key or ko is None or len(ko) > MAX_NAME_CHARS or len(ko.split()) > MAX_NAME_WORDS:
        raise ValueError(f"{name_en!r}: 원문이 비었거나 한글명이 한글·띄어쓰기만의 이름이 아닙니다")
    name_ko = ko
    values = {"name_en": name_en, "name_ko": name_ko, "source": "operator",
              "evidence": evidence, "confirmed_at": now}
    session.execute(
        insert(CoachNameByName).values(name_key=key, **values)
        .on_conflict_do_update(index_elements=[CoachNameByName.name_key], set_=values)
    )


# ------------------------------------------- AI names for new coaches (2026-12-18)

COACH_RULES = "\n".join((
    '너는 한국 축구 서비스의 감독 이름 표기 담당이다. 각 감독의 화면 '
    '표시용 한글 이름을 정한다. teams는 그 감독이 맡은 팀(최근 순)이다.',
    '규칙:',
    '1. 한국 축구 중계·주요 언론에서 널리 쓰는 표기를 확실히 알고 '
    '있으면 그 표기를 쓰고 known_usage=true(예: Pep Guardiola → 펩 과르디올라).',
    '2. 확실히 모르면 이름의 원어(국적·이름의 언어)를 기준으로 '
    '국립국어원 외래어 표기법에 맞춰 음역하고 known_usage=false. 국내 표기를 아는 척하지 '
    '않는다.',
    "3. 이름이 이니셜이면(예: 'E. Maresca'), teams로 누구인지 확실히 알 때만 "
    "통용되는 전체 이름을 쓴다(예: Chelsea의 'E. Maresca' → '엔초 마레스카'). "
    "확실하지 않으면 본명을 추측하지 말고 이니셜은 영어 알파벳 이름으로, 성은 원어 기준으로 "
    "읽고(예: 'J. Smith' → '제이 스미스') confidence=low.",
    '4. 한국·일본·중국 감독은 한국에서 쓰는 이름 순서와 표기를 따른다.',
    '5. 발음 근거가 부족해도 ko=null로 두지 말고 가장 타당한 음역을 쓰고 confidence=low와 '
    'note로 표시한다.',
    '6. confidence: high(확실), medium(대체로 맞지만 다른 표기 가능), low(발음 판단이 '
    '불확실).',
    '7. ko는 한글과 띄어쓰기만 쓴다.',
    '8. note는 confidence가 high가 아니거나 다른 통용 표기가 있을 때만 짧게 쓰고, 그 '
    '밖에는 빈 문자열.',
    '입력의 id를 그대로 유지해 모두 답한다.',
))


def coach_prompt(coaches: list[dict[str, Any]]) -> str:
    asked = [{"id": c["id"], "name": c["name"], "teams": c.get("teams", [])[:3]}
             for c in coaches]
    return COACH_RULES + "\n\n감독 목록(JSON):\n" + json.dumps(asked, ensure_ascii=False)


def checked_coach_answers(asked: Iterable[int], answer: AiAnswer) -> dict[int, AiName]:
    """Answers for asked ids only, once each, in Hangul and spaces within the name bounds
    (a duplicated id is dropped entirely: which answer is meant is not known)."""
    wanted = set(asked)
    seen: dict[int, list[AiName]] = {}
    for item in answer.players:
        seen.setdefault(item.id, []).append(item)
    usable: dict[int, AiName] = {}
    for coach_id, items in seen.items():
        if coach_id not in wanted or len(items) != 1:
            continue
        ko = hangul_name(items[0].ko)
        if ko is None or len(ko) > MAX_NAME_CHARS or len(ko.split()) > MAX_NAME_WORDS:
            continue
        usable[coach_id] = items[0].model_copy(update={"ko": ko})
    return usable


def _ai_evidence(item: AiName, tier: int) -> str:
    note = f", {item.note.strip()}" if item.note.strip() else ""
    return (f"ai {AI_MODEL} {PROMPT_VERSION} round {tier}, {item.confidence}"
            f"{', 통용' if item.known_usage else ''}{note}")[:300]


def save_ai_coach(session: Session, coach_id: int | None, name_en: str, item: AiName,
                  tier: int, now: datetime) -> bool:
    """Store an AI name for a coach still without a row: by id, or by name for a coach the
    provider gives without one. An existing row (any source) is never replaced."""
    evidence = _ai_evidence(item, tier)
    if coach_id is not None:
        stmt = insert(CoachNameKo).values(
            coach_id=coach_id, name_en=name_en, name_ko=item.ko, source="ai",
            evidence=evidence, confirmed_at=now,
        ).on_conflict_do_nothing(index_elements=[CoachNameKo.coach_id])
        return session.execute(stmt.returning(CoachNameKo.coach_id)).first() is not None
    key = name_key(name_en)
    if not key:
        return False
    stmt = insert(CoachNameByName).values(
        name_key=key, name_en=name_en, name_ko=item.ko, source="ai",
        evidence=evidence, confirmed_at=now,
    ).on_conflict_do_nothing(index_elements=[CoachNameByName.name_key])
    return session.execute(stmt.returning(CoachNameByName.name_key)).first() is not None
