"""Official match videos from YouTube (chat 04, 2026-12-14, migration 0030).

- video_channels: the official channels read (domestic broadcasters, leagues, UEFA). `collect`
  reads its uploads; `publish` lets its linked videos reach the match page (the user decides
  per channel). The operator stops a channel from the CLI (no admin screen).
- video_candidates: every new upload seen, with the match it was linked to or why it was held.
  YouTube API data (titles, states) is re-confirmed within 30 days or deleted (developer
  policy III.E.4): linked rows are checked again every day, others are deleted after 30 days.
  Held rows are kept only to improve the rules; there is no operator work list.
- youtube_units (migration 0031): the shared daily quota count (services/youtube_units.py).
"""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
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
    # Its videos play inside KickTab's player. Off for a channel that blocks other sites from
    # embedding (YouTube player error 150, not visible in the API's `embeddable`): its videos
    # are shown as links (checked 2026-12-14, migration 0031).
    embed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Last channels.list answer that confirmed it (operator switches never move it): shown
    # and kept only within 30 days (Codex R3, migration 0031).
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Newest upload read without a gap: the hourly run reads pages back to it (Codex R6).
    scanned_through: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Page to carry on from when a run stopped at the page cap (Codex S4).
    scan_token: Mapped[str | None] = mapped_column(Text)
    # Newest upload seen while that carry-on is open: the next run's newest pages stop there.
    scan_head: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Uploads read but not answered by videos.list yet (private / scheduled, or listed under
    # another channel): id -> first seen (ISO). Asked again each run for 51 hours (Codex A2).
    unresolved: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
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


class YouTubeUnits(Base):
    """Units reserved per Pacific day by every YouTube caller (Codex N4, migration 0031)."""

    __tablename__ = "youtube_units"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    used: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    refused: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
