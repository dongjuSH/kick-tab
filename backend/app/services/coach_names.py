"""Korean coach names by provider coach id (04 lineup stage 2, 2026-12-17), shared by the match
detail and the team page. Only names the user confirmed are stored and shown; a coach without
one keeps the provider's name. Order of trust: operator > confirmed Wikidata item > original.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models.lineup_records import CoachNameKo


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
