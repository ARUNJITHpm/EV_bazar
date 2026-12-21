"""Worker events and battery level on VAHAN phone reports.

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-21

Since 2026-12-19 the moto runs VAHAN whenever it is idle, and its worker
(scripts/phone/worker.sh) freezes the run while the phone is in use. The
console could only see the runner's own reports, so a frozen run looked the
same as a dead one. The worker now reports its state changes too:

    paused    the run is frozen (phone in use, no Wi-Fi, battery low)
    resumed   the phone went idle again and the run continues
    waiting   no run, and why (e.g. phone was in use - next try 15:20)

plus the battery percentage when it was readable. Runner reports also carry
the campaign's snapshot date, so the console can tell a complete campaign that
is already loaded (rows in vahan_monthly_registrations with that snapshot_date)
from one still waiting on the phone. Additive only: the event check is widened
and two nullable columns added; no row is changed.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "event IN ('started', 'progress', 'ended', 'idle')"
NEW = "event IN ('started', 'progress', 'ended', 'idle', 'paused', 'resumed', 'waiting')"


def upgrade() -> None:
    op.add_column("vahan_phone_status", sa.Column("battery_pct", sa.SmallInteger()))
    op.add_column("vahan_phone_status", sa.Column("campaign_snapshot", sa.Date()))
    op.drop_constraint("ck_vahan_phone_event", "vahan_phone_status", type_="check")
    op.create_check_constraint("ck_vahan_phone_event", "vahan_phone_status", NEW)
    op.create_check_constraint(
        "ck_vahan_phone_battery",
        "vahan_phone_status",
        "battery_pct IS NULL OR battery_pct BETWEEN 0 AND 100",
    )
    op.execute(
        """
        INSERT INTO schema_version (version, note)
        VALUES (28, 'VAHAN phone worker events, battery and campaign snapshot')
        """
    )


def downgrade() -> None:
    # Rows with the new events would violate the old check: they go first.
    op.execute("DELETE FROM vahan_phone_status WHERE event IN ('paused', 'resumed', 'waiting')")
    op.drop_constraint("ck_vahan_phone_battery", "vahan_phone_status", type_="check")
    op.drop_constraint("ck_vahan_phone_event", "vahan_phone_status", type_="check")
    op.create_check_constraint("ck_vahan_phone_event", "vahan_phone_status", OLD)
    op.drop_column("vahan_phone_status", "campaign_snapshot")
    op.drop_column("vahan_phone_status", "battery_pct")
    op.execute("DELETE FROM schema_version WHERE version = 28")
