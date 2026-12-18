"""Data of the lineup's player window (04 lineup stage 2, 2026-12-17).

- lineup_team_player_stats: season lines of the players of teams outside the five leagues that
  appeared in a stored lineup, from /players?team=&season=. Read by the match detail only: no
  foreign key to `players` or `competitions` and no row added there, so these players and
  leagues never reach search, schedules, team pages or the Korean-name jobs. The provider's
  league id and name are kept as given (friendlies are not stored).
- lineup_team_syncs: last success / failure of one team season, and when a newly finished
  match was first seen (the team is read again 48 hours after that).
- lineup_record_days: requests this collection reserved per UTC day (its own daily limit, on
  top of the shared budget).
- coach_names_ko: Korean coach names the user confirmed, by provider coach id. Candidates are
  never stored here.
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Integer, Numeric, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class LineupTeamStat(Base):
    __tablename__ = "lineup_team_player_stats"

    team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True
    )
    season: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    player_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    # Provider league; the same id as `competitions.id` when we cover it.
    league_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    league_name: Mapped[str] = mapped_column(Text, nullable=False)
    appearances: Mapped[int | None] = mapped_column(Integer)
    goals: Mapped[int | None] = mapped_column(Integer)
    assists: Mapped[int | None] = mapped_column(Integer)
    rating: Mapped[Decimal | None] = mapped_column(Numeric(5, 3))
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class LineupTeamSync(Base):
    __tablename__ = "lineup_team_syncs"
    __table_args__ = (
        CheckConstraint(
            "finished_count >= 0 AND (row_count IS NULL OR row_count >= 0)",
            name="counts_non_negative",
        ),
    )

    team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True
    )
    season: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure: Mapped[str | None] = mapped_column(Text)
    # Lines stored by the last success (0 = the provider has none for this team season).
    row_count: Mapped[int | None] = mapped_column(Integer)
    # Finished stored matches of the team season already known to the job.
    finished_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    # When a finish not read yet was first / last seen by the job (never the kickoff time).
    new_finish_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    latest_finish_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LineupRecordDay(Base):
    __tablename__ = "lineup_record_days"
    __table_args__ = (CheckConstraint("used >= 0", name="used_non_negative"),)

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    used: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")


class CoachNameKo(Base):
    __tablename__ = "coach_names_ko"
    __table_args__ = (
        CheckConstraint("source IN ('operator', 'wikidata', 'ai')", name="source_allowed"),
        CheckConstraint(
            "source <> 'wikidata' OR wikidata_qid IS NOT NULL", name="wikidata_has_item"
        ),
    )

    coach_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    # The provider's name when it was confirmed.
    name_en: Mapped[str] = mapped_column(Text, nullable=False)
    name_ko: Mapped[str] = mapped_column(Text, nullable=False)
    # operator: the user's own spelling; wikidata: the label of the item the user confirmed;
    # ai: the daily Gemini run for a coach without a row (0035; never replaces a row).
    source: Mapped[str] = mapped_column(Text, nullable=False)
    wikidata_qid: Mapped[str | None] = mapped_column(Text)
    # What the confirmation rests on (e.g. the team the item names).
    evidence: Mapped[str | None] = mapped_column(Text)
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class CoachNameByName(Base):
    """Korean names of coaches the provider gives without an id (0035), keyed by
    `coach_names.name_key` of the provider name. operator > ai, as in `coach_names_ko`."""

    __tablename__ = "coach_names_by_name"
    __table_args__ = (
        CheckConstraint("source IN ('operator', 'ai')", name="source_allowed"),
        CheckConstraint("name_key <> ''", name="key_not_empty"),
    )

    name_key: Mapped[str] = mapped_column(Text, primary_key=True)
    name_en: Mapped[str] = mapped_column(Text, nullable=False)
    name_ko: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[str | None] = mapped_column(Text)
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
