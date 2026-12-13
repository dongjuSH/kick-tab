"""Ledger of the Gemini batch jobs for Korean player names (chat 01, guide §3.2 ⑥).

One row per submission, written and committed before the job is created (Codex 검토
2026-12-12): a lost create answer leaves the row 'submitting' and blocks the next submission
until the provider job is found or the operator confirms it was never accepted. The players of
each request, the cost reserved for it, the measured cost and the outcome are kept here, and a
job is settled in the same transaction as the names it stores.

The batch of 2026-12-12 (runs 7019 submit · 7020 collect) is copied in as settled.

Revision ID: 0028_name_batches
Revises: 0027_name_ko
Create Date: 2026-12-12

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0028_name_batches"
down_revision: str | Sequence[str] | None = "0027_name_ko"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "player_name_batches",
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("round", sa.SmallInteger(), nullable=False),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("batch_name", sa.Text(), nullable=True),
        sa.Column("requests", postgresql.JSONB(), nullable=False),
        sa.Column("players", sa.Integer(), nullable=False),
        sa.Column("expected_usd", sa.Numeric(10, 4), nullable=False),
        sa.Column("reserved_usd", sa.Numeric(10, 4), nullable=False),
        sa.Column("cost_usd", sa.Numeric(10, 4), nullable=True),
        sa.Column("tokens", postgresql.JSONB(), nullable=True),
        sa.Column("result", postgresql.JSONB(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('submitting', 'submitted', 'settled', 'abandoned')",
            name=op.f("ck_player_name_batches_state_allowed"),
        ),
        sa.PrimaryKeyConstraint("display_name", name=op.f("pk_player_name_batches")),
        sa.UniqueConstraint("batch_name", name=op.f("uq_player_name_batches_batch_name")),
    )
    op.create_index(op.f("ix_player_name_batches_state"), "player_name_batches", ["state"])
    op.execute("ALTER TABLE player_name_batches ENABLE ROW LEVEL SECURITY")
    op.execute("""
        INSERT INTO player_name_batches
            (display_name, round, state, batch_name, requests, players, expected_usd,
             reserved_usd, cost_usd, tokens, result, created_at, updated_at)
        SELECT s.params->>'display_name', (s.params->>'round')::smallint, 'settled',
               s.params->>'batch_job', '[]'::jsonb, (s.params->>'players')::int,
               (s.params->>'expected_usd')::numeric, (s.params->>'worst_usd')::numeric,
               (c.params->>'cost_usd')::numeric, c.params->'tokens',
               jsonb_build_object('statuses', c.params->'statuses',
                                  'inserted', c.params->'inserted',
                                  'missing', c.params->'missing',
                                  'collected_by_run', c.id),
               s.started_at, c.finished_at
        FROM sync_runs s
        JOIN sync_runs c ON c.job = 'player_names_ai'
             AND c.params->'collected' ? (s.params->>'batch_job')
        WHERE s.job = 'player_names_ai' AND s.params ? 'batch_job'
    """)


def downgrade() -> None:
    op.drop_index(op.f("ix_player_name_batches_state"), table_name="player_name_batches")
    op.drop_table("player_name_batches")
