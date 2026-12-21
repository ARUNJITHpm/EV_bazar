"""Roaming visibility: targets, agreements, sweeps, sightings.

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-21

ROAMING_VISIBILITY_PLAN Step 1. New tables only; nothing existing changes.
Agreements, sweeps and sightings are append-only. The apps are a code
registry (app/domain/roaming/apps.py), not a table.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NOW = sa.text("now()")


def upgrade() -> None:
    op.create_table(
        "roaming_targets",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("lat", sa.Float(), nullable=False),
        sa.Column("lng", sa.Float(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False, server_default="prospect"),
        sa.Column("home_app", sa.String(32), nullable=False),
        sa.Column("operator", sa.String(128)),
        sa.Column("evse_ids", postgresql.JSONB(none_as_null=True)),
        sa.Column("plugs", postgresql.JSONB(none_as_null=True)),
        sa.Column("station_id", sa.Integer(), sa.ForeignKey("stations.id")),
        sa.Column("owner_station_id", sa.Integer(), sa.ForeignKey("owner_stations.id")),
        sa.Column("note", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180", name="ck_rt_coords"
        ),
        sa.CheckConstraint("kind IN ('prospect','customer')", name="ck_rt_kind"),
    )
    op.create_table(
        "roaming_agreements",
        sa.Column("id", sa.Integer(), sa.Identity(), primary_key=True),
        sa.Column("home_app", sa.String(32), nullable=False),
        sa.Column("partner_app", sa.String(32), nullable=False),
        sa.Column("target_id", sa.Integer(), sa.ForeignKey("roaming_targets.id")),
        sa.Column("starts_on", sa.Date(), nullable=False),
        sa.Column("ends_on", sa.Date()),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("recorded_by", sa.String(64)),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.CheckConstraint("home_app <> partner_app", name="ck_ra_two_apps"),
        sa.CheckConstraint("ends_on IS NULL OR ends_on > starts_on", name="ck_ra_dates"),
    )
    op.create_index("ix_ra_pair", "roaming_agreements", ["home_app", "partner_app"])
    op.create_table(
        "roaming_sweeps",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("app", sa.String(32), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("listings", sa.Integer()),
        sa.Column("source_fetched_at", sa.DateTime(timezone=True)),
        sa.Column("note", sa.Text()),
        sa.CheckConstraint("outcome IN ('complete','partial','failed')", name="ck_rs_outcome"),
    )
    op.create_index("ix_rs_app_started", "roaming_sweeps", ["app", "started_at"])
    op.create_table(
        "roaming_sightings",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("sweep_id", sa.BigInteger(), sa.ForeignKey("roaming_sweeps.id"), nullable=False),
        sa.Column("target_id", sa.Integer(), sa.ForeignKey("roaming_targets.id"), nullable=False),
        sa.Column("result", sa.String(16), nullable=False),
        sa.Column("level", sa.String(16)),
        sa.Column("listing_key", sa.String(255)),
        sa.Column("distance_m", sa.Float()),
        sa.Column("why", sa.Text()),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False, server_default=NOW),
        sa.UniqueConstraint("sweep_id", "target_id", name="uq_rsg_sweep_target"),
        sa.CheckConstraint(
            "result IN ('seen','not_seen','needs_review','not_checked')", name="ck_rsg_result"
        ),
        sa.CheckConstraint(
            "level IS NULL OR level IN ('exact','strong','probable','unresolved')",
            name="ck_rsg_level",
        ),
    )
    op.create_index("ix_rsg_target", "roaming_sightings", ["target_id", "observed_at"])
    op.execute(
        """
        INSERT INTO schema_version (version, note)
        VALUES (30, 'Roaming visibility: targets, agreements, sweeps, sightings')
        """
    )


def downgrade() -> None:
    op.drop_index("ix_rsg_target", table_name="roaming_sightings")
    op.drop_table("roaming_sightings")
    op.drop_index("ix_rs_app_started", table_name="roaming_sweeps")
    op.drop_table("roaming_sweeps")
    op.drop_index("ix_ra_pair", table_name="roaming_agreements")
    op.drop_table("roaming_agreements")
    op.drop_table("roaming_targets")
    op.execute("DELETE FROM schema_version WHERE version = 30")
