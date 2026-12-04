"""Shared API-Football budget (10 SEO A, Codex 설계 검토 2026-12-04).

Every process that holds the API key (server, manual runs, local runs) reserves each request
here before sending it, so the daily budget and the send pace no longer reset with a process.

- api_quota_days: one row per UTC day and bucket ('total' and the four priority buckets).
  `used` is a conservative count: budget reserved for requests (a reservation is never
  returned, also when the process dies before sending) raised to the provider's own count
  when its headers report more.
- api_send_pace: the earliest time the next request may leave, shared by every process.

Revision ID: 0026_api_quota
Revises: 0025_news_without_description
Create Date: 2026-12-05

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0026_api_quota"
down_revision: str | Sequence[str] | None = "0025_news_without_description"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "api_quota_days",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("bucket", sa.Text(), nullable=False),
        sa.Column("used", sa.Integer(), server_default="0", nullable=False),
        sa.Column("denied_cap", sa.Integer(), server_default="0", nullable=False),
        sa.Column("denied_line", sa.Integer(), server_default="0", nullable=False),
        sa.Column("first_denied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_used", sa.Integer(), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "bucket IN ('total', 'live', 'scheduled', 'view', 'backfill')",
            name=op.f("ck_api_quota_days_bucket_allowed"),
        ),
        sa.CheckConstraint(
            "used >= 0 AND denied_cap >= 0 AND denied_line >= 0 "
            "AND (provider_used IS NULL OR provider_used >= 0)",
            name=op.f("ck_api_quota_days_counts_non_negative"),
        ),
        sa.PrimaryKeyConstraint("day", "bucket", name=op.f("pk_api_quota_days")),
    )
    op.create_table(
        "api_send_pace",
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("next_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("provider = 'api_football'", name=op.f("ck_api_send_pace_provider")),
        sa.PrimaryKeyConstraint("provider", name=op.f("pk_api_send_pace")),
    )
    op.execute("INSERT INTO api_send_pace (provider, next_at) VALUES ('api_football', now())")

    # Block the Supabase Data API: RLS on, no policies (guide §6.3).
    op.execute("ALTER TABLE api_quota_days ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE api_send_pace ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("api_send_pace")
    op.drop_table("api_quota_days")
