"""Lineup stage 2: season records of lineup teams outside the five leagues, their collection
state and daily request count, and confirmed Korean coach names.

New tables only; no existing table changes, so the code before it keeps working.

Revision ID: 0034_lineup_records
Revises: 0033_review_moderation
Create Date: 2026-12-17

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034_lineup_records"
down_revision: str | Sequence[str] | None = "0033_review_moderation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "lineup_team_player_stats",
    "lineup_team_syncs",
    "lineup_record_days",
    "coach_names_ko",
)


def _team_season() -> list[sa.Column]:
    return [
        sa.Column(
            "team_id", sa.Integer(), sa.ForeignKey("teams.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("season", sa.Integer(), autoincrement=False, nullable=False),
    ]


def _when(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def upgrade() -> None:
    op.create_table(
        "lineup_team_player_stats",
        *_team_season(),
        sa.Column("player_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("league_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("league_name", sa.Text(), nullable=False),
        sa.Column("appearances", sa.Integer(), nullable=True),
        sa.Column("goals", sa.Integer(), nullable=True),
        sa.Column("assists", sa.Integer(), nullable=True),
        sa.Column("rating", sa.Numeric(5, 3), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("team_id", "season", "player_id", "league_id"),
    )
    op.create_table(
        "lineup_team_syncs",
        *_team_season(),
        _when("synced_at"),
        _when("failed_at"),
        sa.Column("failure", sa.Text(), nullable=True),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("finished_count", sa.Integer(), server_default="0", nullable=False),
        _when("new_finish_at"),
        _when("latest_finish_at"),
        sa.PrimaryKeyConstraint("team_id", "season"),
        sa.CheckConstraint(
            "finished_count >= 0 AND (row_count IS NULL OR row_count >= 0)",
            name="counts_non_negative",
        ),
    )
    op.create_table(
        "lineup_record_days",
        sa.Column("day", sa.Date(), primary_key=True),
        sa.Column("used", sa.Integer(), server_default="0", nullable=False),
        sa.CheckConstraint("used >= 0", name="used_non_negative"),
    )
    op.create_table(
        "coach_names_ko",
        sa.Column("coach_id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("name_en", sa.Text(), nullable=False),
        sa.Column("name_ko", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("wikidata_qid", sa.Text(), nullable=True),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column(
            "confirmed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("source IN ('operator', 'wikidata')", name="source_allowed"),
        sa.CheckConstraint(
            "source <> 'wikidata' OR wikidata_qid IS NOT NULL", name="wikidata_has_item"
        ),
    )
    # Private schema rule of the project: no access through the Supabase data API.
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)
