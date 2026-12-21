"""Roaming visibility: the chargers we watch, the tie-ups declared, what each sweep saw.

ROAMING_VISIBILITY_PLAN Step 1. Four tables:

    roaming_targets      the customer chargers we watch (current state: a row is
                         ended, not deleted, when we stop watching)
    roaming_agreements   declared tie-ups - APPEND-ONLY; a change is a new row,
                         and the latest recorded row for a key is in force
    roaming_sweeps       one row per app per sweep, saying whether that app's
                         read was complete - APPEND-ONLY
    roaming_sightings    one row per sweep per watched charger - APPEND-ONLY

The apps themselves are not a table: ``app/domain/roaming/apps.py`` is a code
registry, so switching an app on is a reviewable diff (the
``domain/polling/sources.py`` rule). ``app`` columns hold its keys.

``competitor_stations`` is untouched: it is a cache that is overwritten, so it
cannot hold history - which is why sightings have their own table.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

JsonColumn = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
BigId = BigInteger().with_variant(Integer(), "sqlite")


def _now() -> Any:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class RoamingTarget(Base):
    """A customer charger we watch across apps."""

    __tablename__ = "roaming_targets"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    lat: Mapped[float] = mapped_column(Float, nullable=False)
    lng: Mapped[float] = mapped_column(Float, nullable=False)
    #: customer: a CPO-services customer's charger; prospect: one we watch before
    #: they sign (the owner's call, 2026-12-21), so the console has real results
    #: to show. When they sign, ``kind`` changes on the same row, so the
    #: charger keeps its whole sighting history.
    kind: Mapped[str] = mapped_column(String(16), nullable=False, server_default="prospect")
    #: The registry key of the app it runs on ("chargemod").
    home_app: Mapped[str] = mapped_column(String(32), nullable=False)
    #: The network, as ``domain/cpo/identity.py`` spells it ("chargeMOD").
    operator: Mapped[str | None] = mapped_column(String(128))
    #: OCPI EVSE ids, when known: ["IN*CMD*E123", ...]. The strongest match.
    evse_ids: Mapped[list[str] | None] = mapped_column(JsonColumn)
    #: [{"standard": "CCS2", "power_kw": 60, "quantity": 2}, ...]
    plugs: Mapped[list[dict[str, Any]] | None] = mapped_column(JsonColumn)
    #: The same place in the charging-network tables, when it is there.
    station_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("stations.id"))
    #: The owner portal's record of it, when its owner signed up.
    owner_station_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("owner_stations.id"))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = _now()
    #: Set when we stop watching it. Its sightings stay.
    ended_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("lat BETWEEN -90 AND 90 AND lng BETWEEN -180 AND 180", name="ck_rt_coords"),
        CheckConstraint("kind IN ('prospect','customer')", name="ck_rt_kind"),
    )


class RoamingAgreement(Base):
    """A declared tie-up. Append-only: the latest recorded row for a key wins."""

    __tablename__ = "roaming_agreements"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    home_app: Mapped[str] = mapped_column(String(32), nullable=False)
    partner_app: Mapped[str] = mapped_column(String(32), nullable=False)
    #: NULL = the whole home network; a row for one charger overrides it.
    target_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("roaming_targets.id"))
    starts_on: Mapped[dt.date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[dt.date | None] = mapped_column(Date)
    #: How we know: "chargeMOD partner list, 2027-01", "the owner told us".
    evidence: Mapped[str] = mapped_column(Text, nullable=False)
    recorded_by: Mapped[str | None] = mapped_column(String(64))
    recorded_at: Mapped[dt.datetime] = _now()

    __table_args__ = (
        CheckConstraint("home_app <> partner_app", name="ck_ra_two_apps"),
        CheckConstraint("ends_on IS NULL OR ends_on > starts_on", name="ck_ra_dates"),
        Index("ix_ra_pair", "home_app", "partner_app"),
    )


class RoamingSweep(Base):
    """One app read once. ``complete`` is the only outcome that can say 'not there'."""

    __tablename__ = "roaming_sweeps"

    id: Mapped[int] = mapped_column(BigId, Identity(), primary_key=True)
    app: Mapped[str] = mapped_column(String(32), nullable=False)
    started_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    #: complete | partial | failed
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    #: How many listings the app returned.
    listings: Mapped[int | None] = mapped_column(Integer)
    #: When the data read was fetched (an inventory sweep reuses the weekly job's rows).
    source_fetched_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("outcome IN ('complete','partial','failed')", name="ck_rs_outcome"),
        Index("ix_rs_app_started", "app", "started_at"),
    )


class RoamingSighting(Base):
    """What one sweep said about one watched charger."""

    __tablename__ = "roaming_sightings"

    id: Mapped[int] = mapped_column(BigId, Identity(), primary_key=True)
    sweep_id: Mapped[int] = mapped_column(BigId, ForeignKey("roaming_sweeps.id"), nullable=False)
    target_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("roaming_targets.id"), nullable=False
    )
    #: seen | not_seen | needs_review | not_checked
    result: Mapped[str] = mapped_column(String(16), nullable=False)
    #: exact | strong | probable | unresolved; NULL when nothing was within reach.
    level: Mapped[str | None] = mapped_column(String(16))
    #: The app's own id for the listing that matched.
    listing_key: Mapped[str | None] = mapped_column(String(255))
    distance_m: Mapped[float | None] = mapped_column(Float)
    why: Mapped[str | None] = mapped_column(Text)
    observed_at: Mapped[dt.datetime] = _now()

    __table_args__ = (
        UniqueConstraint("sweep_id", "target_id", name="uq_rsg_sweep_target"),
        CheckConstraint(
            "result IN ('seen','not_seen','needs_review','not_checked')", name="ck_rsg_result"
        ),
        CheckConstraint(
            "level IS NULL OR level IN ('exact','strong','probable','unresolved')",
            name="ck_rsg_level",
        ),
        Index("ix_rsg_target", "target_id", "observed_at"),
    )
