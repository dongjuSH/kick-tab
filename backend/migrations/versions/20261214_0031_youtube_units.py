"""Shared YouTube quota count, channel confirmation and scan point (Codex 교차 검증 N4,
재검증 R3·R6, 2026-12-14).

- youtube_units: one row per Pacific day, reserved before every request by every caller.
- video_channels.confirmed_at: when YouTube last confirmed the channel (channels.list) —
  apart from updated_at, which operator switches also move. The real time is unknown for
  existing rows: they start at the earlier of updated_at and 2026-12-14 00:00 KST (every
  channel was registered on 2026-12-14), never later than the truth (Codex S3).
- video_channels.scanned_through: the newest upload of the channel read without a gap; the
  hourly run reads pages back to it (an hour with more than 50 uploads, a failed run).
- video_channels.embed: its videos play in KickTab's player; off for channels that block
  other sites from embedding (player error 150, checked 2026-12-14: LaLiga, Ligue 1, UEFA),
  whose videos are shown as links.
- video_channels.unresolved: uploads not answered by videos.list yet, asked again for 51 hours.
- video_channels.scan_token / scan_head: the page a run stopped at (page cap) and the newest
  upload it saw; the next run reads the newest pages down to the head, then carries on.
Additions only: older code never reads them, so this is applied before the code that needs it.

Revision ID: 0031_youtube_units
Revises: 0030_match_videos
Create Date: 2026-12-14

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0031_youtube_units"
down_revision: str | Sequence[str] | None = "0030_match_videos"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "youtube_units",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("used", sa.Integer(), server_default="0", nullable=False),
        sa.Column("refused", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("day", name=op.f("pk_youtube_units")),
    )
    op.execute("ALTER TABLE youtube_units ENABLE ROW LEVEL SECURITY")
    op.add_column(
        "video_channels",
        sa.Column(
            "confirmed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.execute(
        "UPDATE video_channels SET confirmed_at = "
        "LEAST(updated_at, TIMESTAMPTZ '2026-12-14 00:00:00+09')"
    )
    op.add_column(
        "video_channels", sa.Column("scanned_through", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("video_channels", sa.Column("scan_token", sa.Text(), nullable=True))
    op.add_column(
        "video_channels",
        sa.Column(
            "unresolved",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "video_channels",
        sa.Column("embed", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.execute(
        "UPDATE video_channels SET embed = false WHERE handle IN ('@LaLiga', '@Ligue1', '@UEFA')"
    )
    op.add_column(
        "video_channels", sa.Column("scan_head", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("video_channels", "scan_head")
    op.drop_column("video_channels", "embed")
    op.drop_column("video_channels", "unresolved")
    op.drop_column("video_channels", "scan_token")
    op.drop_column("video_channels", "scanned_through")
    op.drop_column("video_channels", "confirmed_at")
    op.drop_table("youtube_units")
