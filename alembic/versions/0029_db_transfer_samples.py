"""db_transfer_samples: the in-app estimate of Neon network transfer.

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-21

The owner chose a rough in-app estimate over Neon's API (CONSOLE_UPDATE_PLAN
Step 6, 2026-12-21). Append-only: each process writes one row per flush.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "db_transfer_samples",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("host_kind", sa.String(16), nullable=False),
        sa.Column("process", sa.String(64), nullable=False),
        sa.Column("queries", sa.Integer(), nullable=False),
        sa.Column("rows", sa.BigInteger(), nullable=False),
        sa.Column("bytes_est", sa.BigInteger(), nullable=False),
        sa.CheckConstraint(
            "queries >= 0 AND rows >= 0 AND bytes_est >= 0", name="ck_db_transfer_nonneg"
        ),
        sa.CheckConstraint("host_kind IN ('space','elsewhere')", name="ck_db_transfer_host"),
    )
    op.create_index("ix_db_transfer_window_end", "db_transfer_samples", ["window_end"])
    op.execute(
        """
        INSERT INTO schema_version (version, note)
        VALUES (29, 'db_transfer_samples: in-app estimate of Neon network transfer')
        """
    )


def downgrade() -> None:
    op.drop_index("ix_db_transfer_window_end", table_name="db_transfer_samples")
    op.drop_table("db_transfer_samples")
    op.execute("DELETE FROM schema_version WHERE version = 29")
