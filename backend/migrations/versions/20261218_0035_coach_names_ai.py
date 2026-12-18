"""Korean coach names by AI and by name: `coach_names_ko.source` also takes 'ai' (new coaches
named by the daily Gemini run), and `coach_names_by_name` holds names of coaches the provider
gives without an id (keyed by the provider name with accents and case ignored).

Revision ID: 0035_coach_names_ai
Revises: 0034_lineup_records
Create Date: 2026-12-18

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0035_coach_names_ai"
down_revision: str | Sequence[str] | None = "0034_lineup_records"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Raw SQL: the naming convention would prefix the full constraint name a second time.
    op.execute("ALTER TABLE coach_names_ko DROP CONSTRAINT ck_coach_names_ko_source_allowed")
    op.execute(
        "ALTER TABLE coach_names_ko ADD CONSTRAINT ck_coach_names_ko_source_allowed"
        " CHECK (source IN ('operator', 'wikidata', 'ai'))"
    )
    op.create_table(
        "coach_names_by_name",
        sa.Column("name_key", sa.Text(), primary_key=True),
        sa.Column("name_en", sa.Text(), nullable=False),
        sa.Column("name_ko", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=True),
        sa.Column(
            "confirmed_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("source IN ('operator', 'ai')", name="source_allowed"),
        sa.CheckConstraint("name_key <> ''", name="key_not_empty"),
    )
    # Private schema rule of the project: no access through the Supabase data API.
    op.execute("ALTER TABLE coach_names_by_name ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("coach_names_by_name")
    op.execute("DELETE FROM coach_names_ko WHERE source = 'ai'")
    op.execute("ALTER TABLE coach_names_ko DROP CONSTRAINT ck_coach_names_ko_source_allowed")
    op.execute(
        "ALTER TABLE coach_names_ko ADD CONSTRAINT ck_coach_names_ko_source_allowed"
        " CHECK (source IN ('operator', 'wikidata'))"
    )
