"""Official match videos from YouTube (chat 04, 2026-12-14, migration 0030).

- video_channels: the official channels read (domestic broadcasters, leagues, UEFA). `collect`
  reads its uploads; `publish` lets its linked videos reach the match page (the user decides
  per channel). The operator stops a channel from the CLI (no admin screen).
- video_candidates: every new upload seen, with the match it was linked to or why it was held.
  YouTube API data (titles, states) is re-confirmed within 30 days or deleted (developer
  policy III.E.4): linked rows are checked again every day, others are deleted after 30 days.
  Held rows are kept only to improve the rules; there is no operator work list.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

CHANNEL_TIERS = ("domestic", "overseas")
VIDEO_KINDS = ("highlight", "key_moments")
# linked: one normally finished match. pending: its match is not finished yet (matched again
# from the stored title later, no API call). held: a rule refused it (hold_reason).
# unavailable: deleted / private / not playable in Korea at the last check.
CANDIDATE_STATES = ("linked", "pending", "held", "unavailable")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class VideoChannel(Base):
    __tablename__ = "video_channels"
    __table_args__ = (CheckConstraint(_in("tier", CHANNEL_TIERS), name="tier_allowed"),)

    channel_id: Mapped[str] = mapped_column(Text, primary_key=True)
    handle: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    tier: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(Text, nullable=False)
    # Competitions this channel holds the rights for; videos of other competitions are held.
    competition_ids: Mapped[list[int]] = mapped_column(ARRAY(Integer), nullable=False)
    uploads_playlist_id: Mapped[str] = mapped_column(Text, nullable=False)
    collect: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    publish: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class VideoCandidate(Base):
    __tablename__ = "video_candidates"
    __table_args__ = (
        CheckConstraint(_in("state", CANDIDATE_STATES), name="state_allowed"),
        CheckConstraint(f"kind IS NULL OR {_in('kind', VIDEO_KINDS)}", name="kind_allowed"),
        CheckConstraint("state <> 'linked' OR fixture_id IS NOT NULL", name="linked_has_match"),
        Index("ix_video_candidates_fixture", "fixture_id"),
        Index("ix_video_candidates_state_checked", "state", "checked_at"),
    )

    video_id: Mapped[str] = mapped_column(Text, primary_key=True)
    channel_id: Mapped[str] = mapped_column(
        ForeignKey("video_channels.channel_id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    # Matching input only (never sent to the browser); deleted with the row.
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    kind: Mapped[str | None] = mapped_column(Text)
    fixture_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("fixtures.id", ondelete="CASCADE")
    )
    state: Mapped[str] = mapped_column(Text, nullable=False)
    hold_reason: Mapped[str | None] = mapped_column(Text)
    privacy: Mapped[str] = mapped_column(Text, nullable=False)
    embeddable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    plays_in_korea: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # Taken down by the operator (wrong match): never shown or linked again.
    removed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Last videos.list answer that confirmed this row (re-confirmed within 30 days or deleted).
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
