"""Heartbeat of a running sync job (10 운영 보완, Codex 교차 검증 2026-12-13 N1).

A running job refreshes `heartbeat_at` about once a minute. A 'running' row is closed as
interrupted only when its job lock is free and its heartbeat (or start, for rows written
before this column) is older than the expiry, and a new run of the job is skipped while such
a live row exists. Losing only the lock connection therefore no longer marks a live run failed.

Nullable and unused by older code, so it can be applied before the code that writes it.

Revision ID: 0029_sync_run_heartbeat
Revises: 0028_name_batches
Create Date: 2026-12-13

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0029_sync_run_heartbeat"
down_revision: str | Sequence[str] | None = "0028_name_batches"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sync_runs", sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("sync_runs", "heartbeat_at")
