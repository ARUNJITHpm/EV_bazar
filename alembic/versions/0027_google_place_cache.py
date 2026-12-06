"""Google Maps answers for report factors, kept for good.

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-06

One row per paid lookup (the town a site sits in; EV stations within 10 km),
keyed by kind and coordinates. Owner's call: rows never expire and are never
deleted, so a location is paid for once. Additive only.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "google_place_cache",
        sa.Column("cache_key", sa.String(160), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column(
            "fetched_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("raw_response", JSONB(none_as_null=True)),
    )
    op.execute(
        """
        INSERT INTO schema_version (version, note)
        VALUES (27, 'Google Maps answers for report factors, kept for good')
        """
    )


def downgrade() -> None:
    op.drop_table("google_place_cache")
    op.execute("DELETE FROM schema_version WHERE version = 27")
