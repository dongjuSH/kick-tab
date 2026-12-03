"""Public image assets (chat 01, image decision 2026-12-01): crests, flags and player
photos shown from our own copies. Provider URL columns stay as they are.

Revision ID: 0022_image_assets
Revises: 0021_drop_player_season_checks
Create Date: 2026-12-01

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0022_image_assets"
down_revision: str | Sequence[str] | None = "0021_drop_player_season_checks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "image_assets",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("sha256", sa.Text(), nullable=False),
        sa.Column("content_type", sa.Text(), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        sa.Column("blocked_reason", sa.Text(), nullable=True),
        sa.Column("blocked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('crest', 'flag', 'player_photo')", name=op.f("ck_image_assets_kind_allowed")
        ),
        sa.CheckConstraint(
            "status IN ('active', 'blocked')", name=op.f("ck_image_assets_status_allowed")
        ),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_image_assets_sha256_hex")),
        sa.CheckConstraint("byte_size > 0", name=op.f("ck_image_assets_byte_size_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_image_assets")),
        sa.UniqueConstraint("kind", "subject", name=op.f("uq_image_assets_kind")),
    )
    op.create_index("ix_image_assets_sha256", "image_assets", ["sha256"], unique=False)
    op.execute("ALTER TABLE image_assets ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_index("ix_image_assets_sha256", table_name="image_assets")
    op.drop_table("image_assets")
