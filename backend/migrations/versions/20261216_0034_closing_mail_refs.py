"""The mails already written down as closing notices (Codex N36): each counts once, also after
its notice fell or was cancelled. A new table only, applied before the code that needs it.

Revision ID: 0034_closing_mail_refs
Revises: 0033_review_moderation
Create Date: 2026-12-16

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034_closing_mail_refs"
down_revision: str | Sequence[str] | None = "0033_review_moderation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The foreign key needs a short lock on `users`: give up instead of making others wait.
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "closing_mail_refs",
        sa.Column("mail_ref", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_closing_mail_refs_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("mail_ref", name=op.f("pk_closing_mail_refs")),
    )
    op.create_index(op.f("ix_closing_mail_refs_user_id"), "closing_mail_refs", ["user_id"])
    op.execute("ALTER TABLE closing_mail_refs ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("closing_mail_refs")
