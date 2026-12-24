"""Kakao and Google sign-in (user decision 2026-12-18): sign-ups waiting for the KickTab
confirmations, withdrawals that wait for Kakao to end its link, and the notices Kakao sends
when a member ends the link there.

Additions only (new columns may be empty), so this is applied before the code that needs it
and the code before it keeps working.

Revision ID: 0036_social_signups
Revises: 0035_coach_names_ai
Create Date: 2026-12-18

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0036_social_signups"
down_revision: str | Sequence[str] | None = "0035_coach_names_ai"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _when(name: str, nullable: bool = True, **kwargs: object) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable, **kwargs)


def upgrade() -> None:
    # `users` is in use: give up instead of making every later request wait (see 0033).
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("users", _when("withdrawal_started_at"))
    op.add_column(
        "users",
        sa.Column("withdrawal_state", postgresql.JSONB(none_as_null=True), nullable=True),
    )

    op.create_table(
        "social_signups",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("key_hash", sa.Text(), nullable=True),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("provider_user_id", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("email_trusted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("return_to", sa.Text(), nullable=True),
        sa.Column("code_hash", sa.Text(), nullable=True),
        _when("last_sent_at"),
        sa.Column("failed_attempts", sa.Integer(), server_default="0", nullable=False),
        _when("verified_at"),
        _when("expires_at", nullable=False),
        _when("consumed_at"),
        _when("created_at", nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            "provider IN ('kakao', 'google')", name=op.f("ck_social_signups_provider_allowed")
        ),
        sa.CheckConstraint(
            "failed_attempts >= 0", name=op.f("ck_social_signups_failed_attempts_positive")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_social_signups")),
        sa.UniqueConstraint("key_hash", name="uq_social_signups_key_hash"),
    )
    op.create_index(
        "ix_social_signups_provider_user", "social_signups", ["provider", "provider_user_id"]
    )
    op.create_index(op.f("ix_social_signups_expires_at"), "social_signups", ["expires_at"])

    op.create_table(
        "kakao_unlink_notices",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("provider_user_id", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("app_id", sa.Text(), nullable=False),
        _when("received_at", nullable=False),
        _when("processed_at"),
        sa.Column("result", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "result IN ('still_linked', 'member_deleted', 'signup_deleted', 'nothing_found', "
            "'unknown_reason')",
            name=op.f("ck_kakao_unlink_notices_result_allowed"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kakao_unlink_notices")),
    )
    op.create_index(
        op.f("ix_kakao_unlink_notices_received_at"), "kakao_unlink_notices", ["received_at"]
    )
    for table in ("social_signups", "kakao_unlink_notices"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    """Never run on the shared database: a withdrawal in progress would be forgotten."""
    op.drop_table("kakao_unlink_notices")
    op.drop_table("social_signups")
    op.drop_column("users", "withdrawal_state")
    op.drop_column("users", "withdrawal_started_at")
