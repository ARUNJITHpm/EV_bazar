"""What a customer told us about their own site (the details link).

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-06

Append-only: one row per form submission; a correction is a new row and the
report reads the latest. Every answer is nullable because "I don't know" is
an answer. Additive only.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "site_details",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("site_id", sa.Uuid(), sa.ForeignKey("sites.site_id"), nullable=False),
        sa.Column(
            "submitted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("entry_exit_width_m", sa.Float()),
        sa.Column("parking_spaces", sa.Integer()),
        sa.Column("plot_area_m2", sa.Float()),
        sa.Column("owns_land", sa.Boolean()),
        sa.Column("rent_paise_per_month", sa.BigInteger()),
        sa.Column("night_lit", sa.Boolean()),
        sa.Column("signal_good", sa.Boolean()),
        sa.Column("second_entrance", sa.Boolean()),
    )
    op.create_index("ix_site_details_site_id", "site_details", ["site_id"])
    op.execute(
        """
        INSERT INTO schema_version (version, note)
        VALUES (26, 'Customer-stated site details, by link')
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM schema_version WHERE version = 26")
    op.drop_index("ix_site_details_site_id", table_name="site_details")
    op.drop_table("site_details")
