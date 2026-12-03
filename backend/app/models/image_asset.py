"""Public image assets (chat 01, image decision 2026-12-01, guide §6 '이미지').

Crests, flags and player photos are shown only from our own copies, served at our own
address (`/api/v1/images/{sha256}`), so a visitor's browser never loads a provider or
Wikimedia URL. A row is the asset chosen for one subject; the provider's own URL columns
(`teams.logo_url`, `players.photo_url`) stay untouched and a collection run never
overwrites a chosen asset. The file itself lives in Supabase Storage (the kept copy) and
in each server's disk cache.
"""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, Integer, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

IMAGE_KINDS = ("crest", "flag", "player_photo")
IMAGE_STATUSES = ("active", "blocked")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class ImageAsset(Base):
    __tablename__ = "image_assets"
    __table_args__ = (
        UniqueConstraint("kind", "subject"),
        CheckConstraint(_in("kind", IMAGE_KINDS), name="kind_allowed"),
        CheckConstraint(_in("status", IMAGE_STATUSES), name="status_allowed"),
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_hex"),
        CheckConstraint("byte_size > 0", name="byte_size_positive"),
        # The image route looks a file up by its hash; one file may serve several subjects.
        Index("ix_image_assets_sha256", "sha256"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    # Who the image shows: team id ("33"), country name as in the flag seed ("England"),
    # or player id. Text so every kind fits one unique key.
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    # Where the file came from (provider image server or the Commons file).
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    # Content hash: the public URL and the Storage object name, so a changed file gets a
    # new address and a year-long browser cache is safe.
    sha256: Mapped[str] = mapped_column(Text, nullable=False)
    content_type: Mapped[str] = mapped_column(Text, nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    # blocked: taken down one by one (e.g. a club asks); the subject shows the placeholder
    # while its name and data stay.
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="active")
    blocked_reason: Mapped[str | None] = mapped_column(Text)
    blocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
