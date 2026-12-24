"""Demand models: the private fitted numbers behind the usage forecast.

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-24

One new append-only table; nothing existing changes.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0031"
down_revision: str | None = "0030"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "demand_models",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("model_version", sa.String(32), nullable=False),
        sa.Column("params", postgresql.JSONB(), nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column(
            "fitted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
    )
    op.execute(
        "CREATE RULE demand_models_no_update AS ON UPDATE TO demand_models DO INSTEAD NOTHING"
    )
    op.execute(
        "CREATE RULE demand_models_no_delete AS ON DELETE TO demand_models DO INSTEAD NOTHING"
    )
    op.execute(
        """
        INSERT INTO schema_version (version, note)
        VALUES (31, 'Demand models: private fitted numbers behind the usage forecast')
        """
    )


def downgrade() -> None:
    op.drop_table("demand_models")
    op.execute("DELETE FROM schema_version WHERE version = 31")
