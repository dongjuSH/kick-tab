"""Korean display names of players and teams (chat 01, guide §3.2 ⑥, user decision 2026-12-10).

One row per provider player / team id: the provider's own name, the Korean name shown and
where it came from. Order of trust: operator > Wikidata > AI transliteration. A row the
operator confirmed (`locked`) is never overwritten by an automatic job; the screen shows
`name_ko` when present and the provider name otherwise (English search keeps working).

- player_names: every player a screen may show (squads, rankings, lineups, ratings, transfers,
  timeline). Players missing from `players` are first added from /players/profiles.
- team_names_ko: teams without a seeded `teams.name_ko`, including transfer clubs that are not
  in `teams` (no foreign key). A seeded `teams.name_ko` always wins over this table.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    Text,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, column_property, mapped_column

from app.db.base import Base
from app.models.reference import Team

# operator: typed or checked by the operator. wikidata: the item's Korean label.
# ai: Gemini transliteration. none: no Korean name (e.g. only an initial is known).
NAME_SOURCES = ("operator", "wikidata", "ai", "none")
# confirmed: operator-checked. checked: Wikidata label accepted by the rules.
# generated: AI answer accepted without review (confidence high, usage known or plain
# transliteration). needs_review: waits for the operator. unavailable: kept in English.
NAME_STATUSES = ("confirmed", "checked", "generated", "needs_review", "unavailable")
CONFIDENCES = ("high", "medium", "low")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IS NULL OR {column} IN ({', '.join(repr(v) for v in values)})"


class _NameColumns:
    name_en: Mapped[str] = mapped_column(Text, nullable=False)
    name_ko: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    wikidata_qid: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[str | None] = mapped_column(Text)
    # The model said it knows the spelling Korean broadcasters and press use (not checked).
    known_usage: Mapped[bool | None] = mapped_column(Boolean)
    note: Mapped[str | None] = mapped_column(Text)
    ai_model: Mapped[str | None] = mapped_column(Text)
    prompt_version: Mapped[str | None] = mapped_column(Text)
    # 1·2·3: the AI round that wrote the name (user decision 2026-12-10: three rounds, the
    # real cost reported after each). Also the unit for removing a round's names.
    ai_round: Mapped[int | None] = mapped_column(SmallInteger)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


def _checks() -> tuple[CheckConstraint, ...]:
    return (
        CheckConstraint(f"source IN ({', '.join(repr(v) for v in NAME_SOURCES)})",
                        name="source_allowed"),
        CheckConstraint(f"status IN ({', '.join(repr(v) for v in NAME_STATUSES)})",
                        name="status_allowed"),
        CheckConstraint(_in("confidence", CONFIDENCES), name="confidence_allowed"),
        # A shown name has a source that can give one; 'none' never carries a name.
        CheckConstraint("(source = 'none') = (name_ko IS NULL)", name="name_matches_source"),
    )


class PlayerName(_NameColumns, Base):
    __tablename__ = "player_names"
    __table_args__ = _checks()

    player_id: Mapped[int] = mapped_column(
        ForeignKey("players.id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )


class TeamNameKo(_NameColumns, Base):
    __tablename__ = "team_names_ko"
    __table_args__ = _checks()

    # Provider team id; transfer clubs need not be in `teams`.
    team_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)


# submitting: written before the job is created; stays so when the create answer is lost
# (blocks the next submission until reconciled). submitted: the provider job name is known.
# settled: answers stored and cost counted in one transaction. abandoned: the operator
# confirmed the provider never accepted it.
BATCH_STATES = ("submitting", "submitted", "settled", "abandoned")


class PlayerNameBatch(Base):
    """Ledger of the Gemini batch jobs for player names (Codex 검토 2026-12-12)."""

    __tablename__ = "player_name_batches"
    __table_args__ = (
        CheckConstraint(f"state IN ({', '.join(repr(v) for v in BATCH_STATES)})",
                        name="state_allowed"),
    )

    # Our own id, also the job's display name at the provider (how a lost job is found).
    display_name: Mapped[str] = mapped_column(Text, primary_key=True)
    round: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    batch_name: Mapped[str | None] = mapped_column(Text, unique=True)
    # [{"key": "<display_name>:<i>", "ids": [...], "reserved_usd": x}] in request order.
    requests: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    players: Mapped[int] = mapped_column(Integer, nullable=False)
    expected_usd: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    # Upper bound before submitting: input bytes (+ schema and request margin) and the
    # output cap of every request, at Batch prices.
    reserved_usd: Mapped[Decimal] = mapped_column(Numeric(10, 4), nullable=False)
    # Measured; a response without token counts is charged its reserved share.
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 4))
    tokens: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


# Statuses a screen shows (user decision 2026-12-12: 'needs_review' stays in English).
SHOWN_STATUSES = ("confirmed", "checked", "generated")

# The Korean name a screen shows for a team: the seeded `teams.name_ko`, else a shown name of
# `team_names_ko`. Read wherever a team name is shown (NULL = show `name_en`).
Team.korean_name = column_property(
    func.coalesce(
        Team.name_ko,
        select(TeamNameKo.name_ko)
        .where(TeamNameKo.team_id == Team.id, TeamNameKo.status.in_(SHOWN_STATUSES))
        .correlate_except(TeamNameKo)
        .scalar_subquery(),
    )
)
