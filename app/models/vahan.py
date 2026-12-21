"""``vahan_ev_registrations`` - PART 4.1, EV vehicle counts per district.

The demand layer's raw input: how many electric vehicles are registered in each
district, split by vehicle class, read from the government's VAHAN dashboard.

**A time series, never overwritten.** VAHAN publishes a *cumulative* count - the
running total of every EV ever registered - so a single reading carries no sense
of momentum, and PLAN 4.1 is emphatic that momentum is what matters ("weight the
12-month growth rate above absolute count"). Two things follow from that:

  * ``period`` names the window a row covers - a calendar year ("2024") for the
    year-on-year growth the model leans on, or "till_today" for the all-time
    cumulative. Storing per-year rows is what makes a growth rate computable at
    all.
  * ``snapshot_date`` is the capture vintage - when WE scraped it. A re-scrape
    next month is a NEW snapshot, not an overwrite, so the record only ever
    grows and an old report still sees the numbers it was built on.

**Tall, not wide.** One row per (district, snapshot, period, fuel, vehicle
class). VAHAN's category axis is open-ended - two-wheelers through buses and
heavy goods - and a wide table would need a migration every time the source adds
a column or we widen what we keep. A class is stored *verbatim* under its VAHAN
code so nothing is silently collapsed; "which classes count as commercial" is a
read-time decision, made where it can be seen, not baked into the schema.

**District, resolved from the RTO office coordinate.** VAHAN reports per RTO, not
per district; each RTO's office point is run through PLAN 1.4 once at ingest and
its counts are summed into that district (``rto_count`` records how many). NULL
district = the point could not be placed - the state is still known, so a
state-level total survives.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.api_usage import BigIntPk, JsonColumn
from app.models.base import Base


class VahanEvRegistration(Base):
    __tablename__ = "vahan_ev_registrations"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)

    #: Resolved once on ingest via PLAN 1.4 from the RTO office coordinate.
    #: NULL = the point could not be placed in any district polygon.
    lgd_district_code: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("districts.lgd_district_code")
    )
    #: Known even when the district is not: it comes from the RTO's own state,
    #: not from the point-in-polygon step, so a state total never goes missing.
    lgd_state_code: Mapped[int | None] = mapped_column(Integer, ForeignKey("states.lgd_state_code"))

    #: When WE captured this from the portal. VAHAN carries no as-of date, so
    #: this is the reading's identity in the time series.
    snapshot_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    #: The window this count covers: a calendar year ("2024") for growth, or
    #: "till_today" for the all-time cumulative. Part of the identity so a
    #: snapshot can hold several years side by side.
    period: Mapped[str] = mapped_column(String(16), nullable=False)

    #: VAHAN fuel label, verbatim: "ELECTRIC(BOV)" or "PURE EV".
    fuel_category: Mapped[str] = mapped_column(String(24), nullable=False)
    #: VAHAN vehicle-category code, verbatim and uppercased: "2WN", "3WT",
    #: "LMV", "LPV", "LGV", "OMNI BUS", "HGV", ... or the row's "TOTAL". Kept raw
    #: so no class is silently folded away.
    vehicle_class: Mapped[str] = mapped_column(String(16), nullable=False)

    count: Mapped[int] = mapped_column(Integer, nullable=False)
    #: How many RTOs were summed into this district row. Transparency: a district
    #: served by four RTOs should say so.
    rto_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")

    #: sha256 of the scrape CSV this row was ingested from - provenance, so a
    #: figure can be traced back to the exact capture that produced it.
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    ingested_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # One row per (district, snapshot, period, fuel, class). nulls-not-
        # distinct so the unplaced-district bucket collapses to one row too,
        # keeping a same-day re-ingest idempotent rather than doubling it.
        UniqueConstraint(
            "lgd_district_code",
            "snapshot_date",
            "period",
            "fuel_category",
            "vehicle_class",
            name="uq_vahan_slice",
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_vahan_district", "lgd_district_code"),
        Index("ix_vahan_state_period", "lgd_state_code", "period"),
    )


class VahanMonthlyRegistration(Base):
    """EV registrations IN each month, read month-wise from the dashboard.

    Separate from ``vahan_ev_registrations`` on purpose: that table's readers
    (the console, the report, the demand layer) sum yearly periods, and monthly
    rows beside them would be counted twice. See ``app.domain.vahan.monthly``.

    ``geography`` says what a NULL district means: a ``state`` row is a
    state-wide read (the maker breakdown is read once per state); a ``district``
    row with a NULL district is an RTO whose office could not be placed. Like
    the yearly table, a re-scrape is a new ``snapshot_date``, never an
    overwrite - recent months keep being revised by late RTO uploads, and the
    snapshot's own month is partial.
    """

    __tablename__ = "vahan_monthly_registrations"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    geography: Mapped[str] = mapped_column(String(8), nullable=False)
    lgd_district_code: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("districts.lgd_district_code")
    )
    lgd_state_code: Mapped[int | None] = mapped_column(Integer, ForeignKey("states.lgd_state_code"))
    snapshot_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    #: First day of the month the registrations happened in.
    month: Mapped[dt.date] = mapped_column(Date, nullable=False)
    #: "vehicle_category" | "maker" - which dashboard Y-axis produced the row.
    breakdown: Mapped[str] = mapped_column(String(24), nullable=False)
    #: The category code or maker name, verbatim and uppercased. No TOTAL row:
    #: a month's total is the sum of its labels.
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    #: The side-panel fuel filter applied, e.g. "ELECTRIC(BOV)+PURE EV".
    fuel_scope: Mapped[str] = mapped_column(String(64), nullable=False)
    count: Mapped[int] = mapped_column(Integer, nullable=False)
    rto_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    ingested_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "geography",
            "lgd_district_code",
            "lgd_state_code",
            "snapshot_date",
            "month",
            "breakdown",
            "label",
            "fuel_scope",
            name="uq_vahan_monthly_slice",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("geography IN ('district', 'state')", name="ck_vahan_monthly_geography"),
        CheckConstraint(
            "breakdown IN ('vehicle_category', 'maker')", name="ck_vahan_monthly_breakdown"
        ),
        CheckConstraint("EXTRACT(DAY FROM month) = 1", name="ck_vahan_monthly_first_day"),
        Index("ix_vahan_monthly_state_month", "lgd_state_code", "month"),
        Index("ix_vahan_monthly_district", "lgd_district_code"),
    )


class VahanPhoneStatus(Base):
    """One progress report from the phone runner - append-only.

    The phone scrapes VAHAN whenever it is idle and cannot be reached from
    here, so it tells us how far it got: when a run starts, every ~10 minutes
    while it runs, when it ends, and when there is nothing to do. Since 0028 its
    worker also reports pausing (phone in use, no Wi-Fi, battery low), resuming
    and waiting. The console reads the newest rows; a day without one is itself
    the alarm (the phone's worker stopped, or the phone was off / offline).

    This is NOT the scraped data - that reaches Neon only when a campaign is
    complete (``scripts.vahan_from_phone``). A row is a few hundred bytes.
    """

    __tablename__ = "vahan_phone_status"

    id: Mapped[int] = mapped_column(BigIntPk, Identity(), primary_key=True)
    received_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    #: The phone's own clock when it sent the report.
    phone_time: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: Runner: started | progress | ended | idle (nothing to do).
    #: Worker (0028): paused | resumed | waiting - reason in ``stopped_because``.
    event: Mapped[str] = mapped_column(String(16), nullable=False)
    campaign_id: Mapped[str | None] = mapped_column(String(48))
    campaign_kind: Mapped[str | None] = mapped_column(String(16))
    #: running | complete
    campaign_status: Mapped[str | None] = mapped_column(String(16))
    done: Mapped[int | None] = mapped_column(Integer)
    total: Mapped[int | None] = mapped_column(Integer)
    #: Reads still missing per job (CSV name -> count).
    missing: Mapped[dict[str, int] | None] = mapped_column(JsonColumn)
    #: The night's progress when it started - "ended" rows only.
    done_before: Mapped[int | None] = mapped_column(Integer)
    #: Why the run stopped ("ended"), or why the worker paused / is waiting.
    stopped_because: Mapped[str | None] = mapped_column(String(160))
    #: When this night's run started (groups a night's rows together).
    night_started_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    #: Battery percentage when the worker reported, if it could read it (0028).
    battery_pct: Mapped[int | None] = mapped_column(SmallInteger)
    #: The campaign's snapshot date (runner reports, 0028): the key its rows get
    #: in vahan_monthly_registrations, so "complete" can become "loaded".
    campaign_snapshot: Mapped[dt.date | None] = mapped_column(Date)

    __table_args__ = (
        CheckConstraint(
            "event IN ('started', 'progress', 'ended', 'idle', 'paused', 'resumed', 'waiting')",
            name="ck_vahan_phone_event",
        ),
        CheckConstraint(
            "battery_pct IS NULL OR battery_pct BETWEEN 0 AND 100", name="ck_vahan_phone_battery"
        ),
        Index("ix_vahan_phone_status_received", "received_at"),
    )
