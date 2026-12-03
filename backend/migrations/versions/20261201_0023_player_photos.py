"""Player photo matching and credits (chat 01, image decision 2026-12-01): API-Football
player -> Wikidata item -> Commons file, with author, source, license and changes.

Revision ID: 0023_player_photos
Revises: 0022_image_assets
Create Date: 2026-12-01

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0023_player_photos"
down_revision: str | Sequence[str] | None = "0022_image_assets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "player_photos",
        sa.Column("player_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("wikidata_qid", sa.Text(), nullable=True),
        sa.Column("commons_file", sa.Text(), nullable=True),
        sa.Column("source_page", sa.Text(), nullable=True),
        sa.Column("author", sa.Text(), nullable=True),
        sa.Column("uploader", sa.Text(), nullable=True),
        sa.Column("license_name", sa.Text(), nullable=True),
        sa.Column("license_version", sa.Text(), nullable=True),
        sa.Column("license_url", sa.Text(), nullable=True),
        sa.Column("changes", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('matched', 'no_match', 'ambiguous', 'no_photo')",
            name=op.f("ck_player_photos_status_allowed"),
        ),
        sa.CheckConstraint(
            "status <> 'matched' OR (wikidata_qid IS NOT NULL AND commons_file IS NOT NULL"
            " AND source_page IS NOT NULL AND author IS NOT NULL AND license_name IS NOT NULL"
            " AND license_version IS NOT NULL"
            " AND license_url IS NOT NULL AND changes IS NOT NULL)",
            name=op.f("ck_player_photos_matched_has_credit"),
        ),
        sa.ForeignKeyConstraint(
            ["player_id"],
            ["players.id"],
            name=op.f("fk_player_photos_player_id_players"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("player_id", name=op.f("pk_player_photos")),
    )
    op.execute("ALTER TABLE player_photos ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("player_photos")
