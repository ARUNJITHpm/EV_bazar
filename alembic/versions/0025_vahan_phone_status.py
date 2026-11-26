"""Progress reports from the VAHAN phone runner.

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-17

Append-only: one small row per report (night start, every ~10 minutes while a
night runs, night end). Lets the console show scrape progress without the
phone being plugged into the laptop. The scraped data itself still reaches the
database only when a campaign is complete. Additive only.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "vahan_phone_status",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("phone_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event", sa.String(16), nullable=False),
        sa.Column("campaign_id", sa.String(48)),
        sa.Column("campaign_kind", sa.String(16)),
        sa.Column("campaign_status", sa.String(16)),
        sa.Column("done", sa.Integer()),
        sa.Column("total", sa.Integer()),
        sa.Column("missing", JSONB(none_as_null=True)),
        sa.Column("done_before", sa.Integer()),
        sa.Column("stopped_because", sa.String(160)),
        sa.Column("night_started_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "event IN ('started', 'progress', 'ended', 'idle')", name="ck_vahan_phone_event"
        ),
    )
    op.create_index("ix_vahan_phone_status_received", "vahan_phone_status", ["received_at"])
    op.execute(
        """
        INSERT INTO schema_version (version, note)
        VALUES (25, 'Progress reports from the VAHAN phone runner')
        """
    )


def downgrade() -> None:
    op.drop_table("vahan_phone_status")
    op.execute("DELETE FROM schema_version WHERE version = 25")
