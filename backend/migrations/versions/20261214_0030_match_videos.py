"""Official match videos from YouTube (chat 04, 2026-12-14).

New tables only (video_channels, video_candidates); older code never reads them, so this can
be applied before the code that writes them. RLS on with no policies (guide §6.3).

Revision ID: 0030_match_videos
Revises: 0029_sync_run_heartbeat
Create Date: 2026-12-14

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0030_match_videos"
down_revision: str | Sequence[str] | None = "0029_sync_run_heartbeat"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "video_channels",
        sa.Column("channel_id", sa.Text(), nullable=False),
        sa.Column("handle", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("tier", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("competition_ids", postgresql.ARRAY(sa.Integer()), nullable=False),
        sa.Column("uploads_playlist_id", sa.Text(), nullable=False),
        sa.Column("collect", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("publish", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "tier IN ('domestic', 'overseas')", name=op.f("ck_video_channels_tier_allowed")
        ),
        sa.PrimaryKeyConstraint("channel_id", name=op.f("pk_video_channels")),
    )
    op.create_table(
        "video_candidates",
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column("channel_id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("kind", sa.Text(), nullable=True),
        sa.Column("fixture_id", sa.BigInteger(), nullable=True),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("hold_reason", sa.Text(), nullable=True),
        sa.Column("privacy", sa.Text(), nullable=False),
        sa.Column("embeddable", sa.Boolean(), nullable=False),
        sa.Column("plays_in_korea", sa.Boolean(), nullable=False),
        sa.Column("removed", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "state IN ('linked', 'pending', 'held', 'unavailable')",
            name=op.f("ck_video_candidates_state_allowed"),
        ),
        sa.CheckConstraint(
            "kind IS NULL OR kind IN ('highlight', 'key_moments')",
            name=op.f("ck_video_candidates_kind_allowed"),
        ),
        sa.CheckConstraint(
            "state <> 'linked' OR fixture_id IS NOT NULL",
            name=op.f("ck_video_candidates_linked_has_match"),
        ),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["video_channels.channel_id"],
            name=op.f("fk_video_candidates_channel_id_video_channels"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["fixture_id"],
            ["fixtures.id"],
            name=op.f("fk_video_candidates_fixture_id_fixtures"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("video_id", name=op.f("pk_video_candidates")),
    )
    op.create_index("ix_video_candidates_fixture", "video_candidates", ["fixture_id"])
    op.create_index(
        "ix_video_candidates_state_checked", "video_candidates", ["state", "checked_at"]
    )
    op.execute("ALTER TABLE video_channels ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE video_candidates ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_index("ix_video_candidates_state_checked", table_name="video_candidates")
    op.drop_index("ix_video_candidates_fixture", table_name="video_candidates")
    op.drop_table("video_candidates")
    op.drop_table("video_channels")
