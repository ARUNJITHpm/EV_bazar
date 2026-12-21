"""The console's Owners panel: how the owner portal is doing, in counts only.

CONSOLE_UPDATE_PLAN Step 5. **No personal data leaves this module**: no phone
number, name, address, coordinates or bill image - only counts, and stations
grouped by state. The queries select aggregates and a few numeric columns;
they never select ``owner_accounts.phone`` or ``owner_bill_images.data``
(image bytes are summed by their ``size_bytes`` column, never read).

**Is the forecast band honest?** Every owner forecast is a P10-P90 band for one
month (``owner_peer_v0``: a fixed peer curve, not a fit - see
``domain/owner/forecast.py``). Once that month's bill is in, the bill either
landed inside the band or not. Over many forecasts about 80% should land
inside; far fewer means the band is too narrow. This is a rate over counts,
never a point figure, and nothing here touches money (AGENTS.md rules 1, 6).
A bill corrected later counts as its latest row, as everywhere else
(``service.current_bills``).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.owner import (
    OwnerAccount,
    OwnerBill,
    OwnerBillImage,
    OwnerForecastRecord,
    OwnerStationRecord,
)
from app.models.owner_grid import OwnerGridConsent

RECENT = dt.timedelta(days=30)
#: What share of bills a P10-P90 band should hold, if it is honest.
BAND_EXPECTED = 0.80


@dataclass(frozen=True)
class ForecastRow:
    station_id: int
    target_month: dt.date
    p10: float
    p90: float


@dataclass(frozen=True)
class BillRow:
    id: int
    station_id: int
    period: dt.date
    kwh: float


@dataclass(frozen=True)
class BandCheck:
    #: Forecasts whose month now has a bill.
    checked: int
    inside: int
    below: int
    above: int
    #: Forecasts still waiting for their month's bill.
    waiting: int


def fold_band_check(forecasts: Sequence[ForecastRow], bills: Sequence[BillRow]) -> BandCheck:
    """Pure: each forecast against the bill in force for its month."""
    current: dict[tuple[int, dt.date], float] = {}
    for b in sorted(bills, key=lambda b: b.id):  # a later row is a correction
        current[(b.station_id, b.period)] = b.kwh
    inside = below = above = waiting = 0
    for f in forecasts:
        actual = current.get((f.station_id, f.target_month))
        if actual is None:
            waiting += 1
        elif actual < f.p10:
            below += 1
        elif actual > f.p90:
            above += 1
        else:
            inside += 1
    return BandCheck(inside + below + above, inside, below, above, waiting)


@dataclass(frozen=True)
class OwnersSummary:
    checked_at: dt.datetime
    accounts: int
    accounts_new_30d: int
    accounts_active_30d: int
    stations: int
    stations_new_30d: int
    stations_without_bill: int
    #: (state name, stations) - state level only; "(unknown)" when not placed.
    stations_by_state: list[tuple[str, int]]
    bills: int
    bills_typed: int
    bills_image: int
    bills_new_30d: int
    #: Uploaded bill images: how many, and how much they weigh in the database.
    images: int
    images_mb: float
    grid_consents: int
    forecasts: int
    forecasts_new_30d: int
    #: (model_version, forecasts)
    forecasts_by_model: list[tuple[str, int]] = field(default_factory=list)
    band: BandCheck = field(default_factory=lambda: BandCheck(0, 0, 0, 0, 0))
    band_expected: float = BAND_EXPECTED


def _count(session: Session, stmt: object) -> int:
    return int(session.execute(stmt).scalar() or 0)  # type: ignore[call-overload]


def load(session: Session, now: dt.datetime) -> OwnersSummary:
    since = now - RECENT
    A, S, B, Img, F = (  # noqa: N806 - table aliases
        OwnerAccount,
        OwnerStationRecord,
        OwnerBill,
        OwnerBillImage,
        OwnerForecastRecord,
    )
    bills_by_source = dict(
        session.execute(select(B.source, func.count()).group_by(B.source)).tuples().all()
    )
    billed = select(B.station_id).distinct().scalar_subquery()
    image_n, image_bytes = session.execute(select(func.count(), func.sum(Img.size_bytes))).one()
    by_state = (
        session.execute(
            # Grouped by the bare column: Postgres treats two bound "(unknown)"
            # literals as different expressions and refuses the GROUP BY.
            select(S.state_name, func.count())
            .group_by(S.state_name)
            .order_by(func.count().desc(), S.state_name)
        )
        .tuples()
        .all()
    )
    by_model = (
        session.execute(select(F.model_version, func.count()).group_by(F.model_version))
        .tuples()
        .all()
    )
    forecasts = [
        ForecastRow(int(r[0]), r[1], float(r[2]), float(r[3]))
        for r in session.execute(select(F.station_id, F.target_month, F.p10_kwh, F.p90_kwh)).all()
    ]
    bills = [
        BillRow(int(r[0]), int(r[1]), r[2], float(r[3]))
        for r in session.execute(select(B.id, B.station_id, B.period, B.kwh)).all()
    ]
    return OwnersSummary(
        checked_at=now,
        accounts=_count(session, select(func.count()).select_from(A)),
        accounts_new_30d=_count(session, select(func.count()).where(A.created_at >= since)),
        accounts_active_30d=_count(session, select(func.count()).where(A.last_login_at >= since)),
        stations=_count(session, select(func.count()).select_from(S)),
        stations_new_30d=_count(session, select(func.count()).where(S.created_at >= since)),
        stations_without_bill=_count(session, select(func.count()).where(S.id.not_in(billed))),
        stations_by_state=[(name or "(unknown)", int(n)) for name, n in by_state],
        bills=sum(int(n) for n in bills_by_source.values()),
        bills_typed=int(bills_by_source.get("typed", 0)),
        bills_image=int(bills_by_source.get("image", 0)),
        bills_new_30d=_count(session, select(func.count()).where(B.created_at >= since)),
        images=int(image_n or 0),
        images_mb=round(int(image_bytes or 0) / 1_048_576, 1),
        grid_consents=_count(session, select(func.count()).select_from(OwnerGridConsent)),
        forecasts=len(forecasts),
        forecasts_new_30d=_count(session, select(func.count()).where(F.created_at >= since)),
        forecasts_by_model=[(str(m), int(n)) for m, n in by_model],
        band=fold_band_check(forecasts, bills),
    )
