"""GET /api/internal/owners/summary - the console's Owners panel.

Counts and health only, never personal data (CONSOLE_UPDATE_PLAN Step 5): the
work and the privacy reasoning are in ``app/domain/owner/console_summary.py``.
Guarded by the console login like every console endpoint, and served
``no-store`` like the owner routes.
"""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.internal.owner_privacy import NoStoreRoute
from app.db import get_session
from app.domain.owner import console_summary

router = APIRouter(route_class=NoStoreRoute)


class CountOut(BaseModel):
    name: str
    count: int


class BandCheckOut(BaseModel):
    checked: int
    inside: int
    below: int
    above: int
    waiting: int
    #: The share an honest P10-P90 band should hold (0.80).
    expected_inside: float


class OwnersSummaryOut(BaseModel):
    checked_at: dt.datetime
    accounts: int
    accounts_new_30d: int
    accounts_active_30d: int
    stations: int
    stations_new_30d: int
    stations_without_bill: int
    stations_by_state: list[CountOut]
    bills: int
    bills_typed: int
    bills_image: int
    bills_new_30d: int
    images: int
    images_mb: float
    grid_consents: int
    forecasts: int
    forecasts_new_30d: int
    forecasts_by_model: list[CountOut]
    band: BandCheckOut


@router.get("/owners/summary", response_model=OwnersSummaryOut)
def owners_summary(session: Session = Depends(get_session)) -> OwnersSummaryOut:
    s = console_summary.load(session, dt.datetime.now(dt.UTC))
    fields = {k: v for k, v in vars(s).items() if k not in ("band", "band_expected")}
    return OwnersSummaryOut(
        **{
            **fields,
            "stations_by_state": [CountOut(name=n, count=c) for n, c in s.stations_by_state],
            "forecasts_by_model": [CountOut(name=n, count=c) for n, c in s.forecasts_by_model],
        },
        band=BandCheckOut(**vars(s.band), expected_inside=s.band_expected),
    )
