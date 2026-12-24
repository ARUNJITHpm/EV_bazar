"""What a customer answered in the public assessment.

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-24

One new append-only table; nothing existing changes.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0032"
down_revision: str | None = "0031"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "site_answers",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("site_id", sa.Uuid(), sa.ForeignKey("sites.site_id"), nullable=False),
        sa.Column(
            "answered_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("space", sa.String(16)),
        sa.Column("transformer_kva", sa.Float()),
        sa.Column("transformer_distance_m", sa.Float()),
        sa.Column("intent", sa.String(32)),
    )
    op.create_index("ix_site_answers_site_id", "site_answers", ["site_id"])
    op.execute(
        """
        INSERT INTO schema_version (version, note)
        VALUES (32, 'What a customer answered in the public assessment')
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM schema_version WHERE version = 32")
    op.drop_index("ix_site_answers_site_id", table_name="site_answers")
    op.drop_table("site_answers")
