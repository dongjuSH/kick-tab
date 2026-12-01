"""Korean names of players with a shown photo, for the '이미지 출처' search (chat 01, user
decision 2026-12-01): Wikidata Korean label and aliases and Korean Wikipedia redirects.

Revision ID: 0024_player_name_aliases
Revises: 0023_player_photos
Create Date: 2026-12-01

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0024_player_name_aliases"
down_revision: str | Sequence[str] | None = "0023_player_photos"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "player_photos", sa.Column("names_checked_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_table(
        "player_name_aliases",
        sa.Column("player_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("normalized", sa.Text(), nullable=False),
        sa.Column("alias", sa.Text(), nullable=False),
        sa.Column("is_label", sa.Boolean(), server_default="false", nullable=False),
        sa.ForeignKeyConstraint(
            ["player_id"],
            ["players.id"],
            name=op.f("fk_player_name_aliases_player_id_players"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("player_id", "normalized", name=op.f("pk_player_name_aliases")),
    )
    op.execute("ALTER TABLE player_name_aliases ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("player_name_aliases")
    op.drop_column("player_photos", "names_checked_at")
