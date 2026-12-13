"""Korean display names of players and teams (chat 01, guide §3.2 ⑥, user decision 2026-12-10).

- player_names: provider name, Korean name, source (operator·wikidata·ai·none), status, lock,
  Wikidata item, AI answer details and the AI round (1·2·3) that wrote it.
- team_names_ko: the same for teams without a seeded `teams.name_ko`, keyed by the provider
  team id without a foreign key (transfer clubs need not be in `teams`).
- fixture_events.player_id / assist_id: the provider ids of the timeline, so names are joined
  by id and never by name. Old rows stay null until filled from the provider.

Revision ID: 0027_name_ko
Revises: 0026_api_quota
Create Date: 2026-12-10

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0027_name_ko"
down_revision: str | Sequence[str] | None = "0026_api_quota"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _name_columns() -> list[sa.Column]:
    return [
        sa.Column("name_en", sa.Text(), nullable=False),
        sa.Column("name_ko", sa.Text(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("locked", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("wikidata_qid", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Text(), nullable=True),
        sa.Column("known_usage", sa.Boolean(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("ai_model", sa.Text(), nullable=True),
        sa.Column("prompt_version", sa.Text(), nullable=True),
        sa.Column("ai_round", sa.SmallInteger(), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
            nullable=False,
        ),
    ]


def _checks(table: str) -> list[sa.CheckConstraint]:
    return [
        sa.CheckConstraint(
            "source IN ('operator', 'wikidata', 'ai', 'none')",
            name=op.f(f"ck_{table}_source_allowed"),
        ),
        sa.CheckConstraint(
            "status IN ('confirmed', 'checked', 'generated', 'needs_review', 'unavailable')",
            name=op.f(f"ck_{table}_status_allowed"),
        ),
        sa.CheckConstraint(
            "confidence IS NULL OR confidence IN ('high', 'medium', 'low')",
            name=op.f(f"ck_{table}_confidence_allowed"),
        ),
        sa.CheckConstraint(
            "(source = 'none') = (name_ko IS NULL)",
            name=op.f(f"ck_{table}_name_matches_source"),
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "player_names",
        sa.Column("player_id", sa.Integer(), autoincrement=False, nullable=False),
        *_name_columns(),
        *_checks("player_names"),
        sa.ForeignKeyConstraint(
            ["player_id"], ["players.id"],
            name=op.f("fk_player_names_player_id_players"), ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("player_id", name=op.f("pk_player_names")),
    )
    op.create_index(op.f("ix_player_names_status"), "player_names", ["status"])
    op.execute("ALTER TABLE player_names ENABLE ROW LEVEL SECURITY")

    op.create_table(
        "team_names_ko",
        sa.Column("team_id", sa.Integer(), autoincrement=False, nullable=False),
        *_name_columns(),
        *_checks("team_names_ko"),
        sa.PrimaryKeyConstraint("team_id", name=op.f("pk_team_names_ko")),
    )
    op.create_index(op.f("ix_team_names_ko_status"), "team_names_ko", ["status"])
    op.execute("ALTER TABLE team_names_ko ENABLE ROW LEVEL SECURITY")

    op.add_column("fixture_events", sa.Column("player_id", sa.Integer(), nullable=True))
    op.add_column("fixture_events", sa.Column("assist_id", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("fixture_events", "assist_id")
    op.drop_column("fixture_events", "player_id")
    op.drop_table("team_names_ko")
    op.drop_table("player_names")
