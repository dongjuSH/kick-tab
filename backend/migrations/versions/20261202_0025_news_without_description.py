"""News without a stored description (chat 03, P-08 2026-12-01): the provider description
is read only in memory to classify an article and is never stored or shown, so the column
goes. Only title, source domain, original link and publish time are kept.

Revision ID: 0025_news_without_description
Revises: 0024_player_name_aliases
Create Date: 2026-12-02

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0025_news_without_description"
down_revision: str | Sequence[str] | None = "0024_player_name_aliases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("news_articles", "description")


def downgrade() -> None:
    # The dropped text is not restored; the column comes back empty.
    op.add_column("news_articles", sa.Column("description", sa.Text(), nullable=True))
