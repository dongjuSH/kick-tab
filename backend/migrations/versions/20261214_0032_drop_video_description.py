"""Stored video descriptions dropped (Codex 교차 검증 N3, 2026-12-14).

video_candidates.description was never used for matching; YouTube API data is kept only where
used (policy III.E.4). The code before this change writes the column: apply this only after
the deploy whose code no longer writes it (that code ignores the column, which has a server
default, so it works before and after).

Revision ID: 0032_drop_video_description
Revises: 0031_youtube_units
Create Date: 2026-12-14

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0032_drop_video_description"
down_revision: str | Sequence[str] | None = "0031_youtube_units"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("video_candidates", "description")


def downgrade() -> None:
    op.add_column(
        "video_candidates",
        sa.Column("description", sa.Text(), server_default="", nullable=False),
    )
