"""Player photo matching and credits (chat 01, image decision 2026-12-01, guide §6 '이미지').

One row per player we tried to match: API-Football player ID -> Wikidata item -> Commons file.
A matched row keeps the credit the '이미지 출처' page shows (author, source page, license
name/version/link, changes); the file itself is an `image_assets` row (kind player_photo,
subject = player id). Rows without a photo record why, so the daily job does not ask again
until a later recheck. Provider photo URLs (`players.photo_url`) are never shown.
"""

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

# matched: a photo is kept. no_match: no Wikidata footballer with this birth date and name.
# ambiguous: more than one did. no_photo: matched, but no file passed the license rules.
PHOTO_MATCH_STATUSES = ("matched", "no_match", "ambiguous", "no_photo")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class PlayerPhoto(Base):
    __tablename__ = "player_photos"
    __table_args__ = (
        CheckConstraint(_in("status", PHOTO_MATCH_STATUSES), name="status_allowed"),
        # A kept photo always has its full credit.
        CheckConstraint(
            "status <> 'matched' OR (wikidata_qid IS NOT NULL AND commons_file IS NOT NULL"
            " AND source_page IS NOT NULL AND author IS NOT NULL AND license_name IS NOT NULL"
            " AND license_version IS NOT NULL"
            " AND license_url IS NOT NULL AND changes IS NOT NULL)",
            name="matched_has_credit",
        ),
    )

    player_id: Mapped[int] = mapped_column(
        ForeignKey("players.id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    wikidata_qid: Mapped[str | None] = mapped_column(Text)
    # Commons file name without "File:" and its description page.
    commons_file: Mapped[str | None] = mapped_column(Text)
    source_page: Mapped[str | None] = mapped_column(Text)
    # The photographer or rights holder as Commons states it (plain text), and the account
    # that uploaded the file: they are often different people.
    author: Mapped[str | None] = mapped_column(Text)
    uploader: Mapped[str | None] = mapped_column(Text)
    license_name: Mapped[str | None] = mapped_column(Text)  # e.g. "CC BY-SA"
    license_version: Mapped[str | None] = mapped_column(Text)  # e.g. "4.0"
    license_url: Mapped[str | None] = mapped_column(Text)
    changes: Mapped[str | None] = mapped_column(Text)
    # Why a candidate was not used (safe summary), for review.
    note: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # When the Korean names of the matched item were read (null: not yet; see PlayerNameAlias).
    names_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PlayerNameAlias(Base):
    """Search names of a player with a shown photo, so the '이미지 출처' search finds '홀란',
    '홀란드', '외데고르' or 'Harry Kane' (user decision 2026-12-01: only names the sources give,
    no hand-made nicknames). From the matched Wikidata item: its Korean label (`is_label`, the
    name shown) and aliases, its English label and aliases (API-Football gives 'H. Kane'), and
    the Korean Wikipedia redirects to its article."""

    __tablename__ = "player_name_aliases"

    player_id: Mapped[int] = mapped_column(
        ForeignKey("players.id", ondelete="CASCADE"), primary_key=True, autoincrement=False
    )
    # Search key: lower case without accents, spaces or punctuation (`normalize_name`).
    normalized: Mapped[str] = mapped_column(Text, primary_key=True)
    alias: Mapped[str] = mapped_column(Text, nullable=False)
    is_label: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
