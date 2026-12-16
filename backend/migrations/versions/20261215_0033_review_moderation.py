"""Review moderation (user decision 2026-12-15): hidden reviews, confirmed violations with one
notice mail each, removals shown to their authors, a one-year action history, the operator
account and its extra sign-in check.

Additions only (existing reviews become 'public'; nothing is checked after the fact), so this
is applied before the code that needs it. Going back to code that does not know `visibility`
while a review is hidden would show that review to everyone.

Revision ID: 0033_review_moderation
Revises: 0032_drop_video_description
Create Date: 2026-12-15

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033_review_moderation"
down_revision: str | Sequence[str] | None = "0032_drop_video_description"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = (
    "review_strikes",
    "review_mail_sends",
    "closing_notices",
    "review_removals",
    "review_moderation_log",
    "admin_confirmations",
)
REASONS = "reason IN ('abuse', 'obscene', 'spam', 'personal_data', 'illegal', 'off_topic')"


def _when(name: str, nullable: bool = True, **kwargs: object) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable, **kwargs)


def _user() -> sa.Column:
    return sa.Column("user_id", sa.Uuid(), nullable=False)


def _user_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["user_id"], ["users.id"], name=op.f(f"fk_{table}_user_id_users"), ondelete="CASCADE"
    )


def upgrade() -> None:
    # `users` and `reviews` are in use. Waiting for their locks would make every later request
    # wait behind this one: give up instead (nothing is changed) and run it again.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "reviews", sa.Column("visibility", sa.Text(), server_default="public", nullable=False)
    )
    op.add_column("reviews", sa.Column("version", sa.Integer(), server_default="1", nullable=False))
    op.add_column("reviews", sa.Column("hold_reason", sa.Text(), nullable=True))
    op.add_column("reviews", sa.Column("hold_next", sa.Text(), nullable=True))
    op.add_column("reviews", _when("held_since"))
    op.add_column("reviews", _when("hold_alerted_at"))
    op.create_check_constraint(
        op.f("ck_reviews_visibility_allowed"), "reviews", "visibility IN ('public', 'hidden')"
    )
    op.create_check_constraint(
        op.f("ck_reviews_hidden_has_reason"),
        "reviews",
        "visibility = 'public' OR (hold_reason IS NOT NULL AND held_since IS NOT NULL)",
    )
    op.create_index(
        "ix_reviews_held_since",
        "reviews",
        ["held_since"],
        postgresql_where=sa.text("visibility = 'hidden'"),
    )
    op.add_column(
        "users",
        sa.Column("review_closing", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "users",
        sa.Column("is_admin", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.add_column(
        "users",
        sa.Column("review_mail_count", sa.SmallInteger(), server_default="0", nullable=False),
    )
    op.add_column("users", _when("review_manual_until"))
    # Every restriction so far was set by hand.
    op.execute("UPDATE users SET review_manual_until = review_restricted_until")
    op.add_column(
        "users", sa.Column("review_terms", sa.Text(), server_default="applied", nullable=False)
    )
    op.create_check_constraint(
        op.f("ck_users_review_terms_allowed"),
        "users",
        "review_terms IN ('applied', 'old', 'refused')",
    )
    op.create_index(
        "uq_users_one_admin",
        "users",
        ["is_admin"],
        unique=True,
        postgresql_where=sa.text("is_admin"),
    )
    _purposes("'signup', 'password_reset', 'admin'")

    op.create_table(
        "review_strikes",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        _user(),
        sa.Column("step", sa.SmallInteger(), nullable=False),
        _when("confirmed_at", nullable=False),
        _when("restricted_until"),
        _when("voided_at"),
        sa.Column("appeal_open", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("mail_state", sa.Text(), server_default="waiting", nullable=False),
        sa.Column("mail_key", sa.Uuid(), nullable=False),
        sa.Column("mail_message", sa.Text(), nullable=True),
        sa.Column("mail_attempts", sa.Integer(), server_default="0", nullable=False),
        _when("mail_next_at"),
        _when("mail_first_attempt_at"),
        _when("mail_last_attempt_at"),
        sa.Column("mail_uncertain", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _when("mail_accepted_at"),
        sa.Column("mail_event", sa.Text(), nullable=True),
        _when("mail_event_at"),
        sa.Column("mail_ref", sa.Text(), nullable=True),
        sa.Column("mail_outdated", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("mail_facts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("mail_given", sa.Integer(), nullable=True),
        _when("mail_given_at"),
        sa.Column("mail_told", sa.Integer(), nullable=True),
        sa.CheckConstraint("step BETWEEN 1 AND 4", name=op.f("ck_review_strikes_step_range")),
        sa.CheckConstraint(
            "mail_state IN ('waiting', 'sending', 'accepted', 'failed', 'unknown', 'manual', "
            "'cancelled')",
            name=op.f("ck_review_strikes_mail_state_allowed"),
        ),
        sa.CheckConstraint(
            "mail_event IN ('delivered', 'bounced')",
            name=op.f("ck_review_strikes_mail_event_allowed"),
        ),
        _user_fk("review_strikes"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_review_strikes")),
        sa.UniqueConstraint("mail_ref", name="uq_review_strikes_mail_ref"),
    )
    op.create_index(
        "uq_review_strikes_user_step",
        "review_strikes",
        ["user_id", "step"],
        unique=True,
        postgresql_where=sa.text("voided_at IS NULL"),
    )
    op.create_index(
        "ix_review_strikes_mail_state", "review_strikes", ["mail_state", "mail_next_at"]
    )

    op.create_table(
        "review_mail_sends",
        sa.Column("key", sa.Uuid(), nullable=False),
        _when("at", nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_review_mail_sends")),
    )
    op.create_index(op.f("ix_review_mail_sends_at"), "review_mail_sends", ["at"])
    op.create_table(
        "closing_notices",
        _user(),
        sa.Column("reason", sa.Text(), nullable=False),
        _when("arrived_at", nullable=False),
        sa.Column("proof", sa.Text(), nullable=False),
        sa.Column("mail_ref", sa.Text(), nullable=False),
        sa.Column("appeal_open", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("strike_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(REASONS, name=op.f("ck_closing_notices_reason_allowed")),
        _user_fk("closing_notices"),
        sa.ForeignKeyConstraint(
            ["strike_id"],
            ["review_strikes.id"],
            name=op.f("fk_closing_notices_strike_id_review_strikes"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name=op.f("pk_closing_notices")),
    )
    op.create_index(op.f("ix_closing_notices_strike_id"), "closing_notices", ["strike_id"])

    op.create_table(
        "review_removals",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        _user(),
        sa.Column("fixture_id", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        _when("removed_at", nullable=False),
        sa.Column("strike_id", sa.BigInteger(), nullable=True),
        sa.Column("by_request", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _when("seen_at"),
        _when("overturned_at"),
        sa.CheckConstraint(REASONS, name=op.f("ck_review_removals_reason_allowed")),
        _user_fk("review_removals"),
        sa.ForeignKeyConstraint(
            ["fixture_id"],
            ["fixtures.id"],
            name=op.f("fk_review_removals_fixture_id_fixtures"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["strike_id"],
            ["review_strikes.id"],
            name=op.f("fk_review_removals_strike_id_review_strikes"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_review_removals")),
    )
    op.create_index("ix_review_removals_user", "review_removals", ["user_id", "removed_at"])
    op.create_index(op.f("ix_review_removals_strike_id"), "review_removals", ["strike_id"])

    op.create_table(
        "review_moderation_log",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        _user(),
        sa.Column("review_id", sa.BigInteger(), nullable=True),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("ground", sa.Text(), nullable=True),
        sa.Column("measure_id", sa.BigInteger(), nullable=True),
        _when("at", nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            "action IN ('held', 'released', 'passed_on_edit', 'removed', 'withdrawn', "
            "'overturned', 'told')",
            name=op.f("ck_review_moderation_log_action_allowed"),
        ),
        _user_fk("review_moderation_log"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_review_moderation_log")),
    )
    op.create_index(op.f("ix_review_moderation_log_user_id"), "review_moderation_log", ["user_id"])
    op.create_index(op.f("ix_review_moderation_log_at"), "review_moderation_log", ["at"])

    op.create_table(
        "admin_confirmations",
        sa.Column("family_id", sa.Uuid(), nullable=False),
        _user(),
        _when("confirmed_at", nullable=False),
        _when("expires_at", nullable=False),
        _user_fk("admin_confirmations"),
        sa.PrimaryKeyConstraint("family_id", name=op.f("pk_admin_confirmations")),
    )
    op.create_index(op.f("ix_admin_confirmations_user_id"), "admin_confirmations", ["user_id"])
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")


def _purposes(values: str) -> None:
    name = op.f("ck_email_verifications_purpose_allowed")
    op.drop_constraint(name, "email_verifications", type_="check")
    op.create_check_constraint(name, "email_verifications", f"purpose IN ({values})")


def downgrade() -> None:
    for table in ("admin_confirmations", "review_moderation_log", "review_removals"):
        op.drop_table(table)
    for table in ("closing_notices", "review_mail_sends", "review_strikes"):
        op.drop_table(table)
    op.execute("DELETE FROM email_verifications WHERE purpose = 'admin'")
    _purposes("'signup', 'password_reset'")
    op.drop_index("uq_users_one_admin", table_name="users")
    op.drop_column("users", "is_admin")
    op.drop_column("users", "review_closing")
    op.drop_constraint(op.f("ck_users_review_terms_allowed"), "users", type_="check")
    op.drop_column("users", "review_terms")
    op.drop_column("users", "review_manual_until")
    op.drop_column("users", "review_mail_count")
    op.drop_index("ix_reviews_held_since", table_name="reviews")
    op.drop_constraint(op.f("ck_reviews_hidden_has_reason"), "reviews", type_="check")
    op.drop_constraint(op.f("ck_reviews_visibility_allowed"), "reviews", type_="check")
    for column in ("hold_alerted_at", "held_since", "hold_next", "hold_reason"):
        op.drop_column("reviews", column)
    for column in ("version", "visibility"):
        op.drop_column("reviews", column)
