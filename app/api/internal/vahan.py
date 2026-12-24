"""VAHAN vehicle counts - PART 4.1, the console read side.

Read-only views over ``vahan_ev_registrations``: how many EVs each state and
district holds, how fast that is growing, and the split by vehicle class. Growth
is the headline, not the absolute - PLAN 4.1 weights the 12-month rate above the
count - so every row that can carries a year-on-year figure, computed by the same
pure ``annual_growth`` the tests pin.

Everything reads the LATEST snapshot only (the current picture); older snapshots
stay in the table as the time series the growth rate is drawn from.

Guarded: mounted on the ``guarded`` router in ``api/internal/__init__.py``.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.db import get_session
from app.domain.vahan.parse import (
    BUS,
    FOUR_WHEELER,
    GOODS,
    THREE_WHEELER,
    TWO_WHEELER,
    annual_growth,
)
from app.models.reference import District, State
from app.models.vahan import VahanEvRegistration, VahanMonthlyRegistration

router = APIRouter()

TOTAL_CLASS = "TOTAL"

#: Read-time roll-up of VAHAN class codes into the buckets a site cares about.
#: Order matters only for display; membership is from parse.py's advisory sets.
_CLASS_GROUPS: tuple[tuple[str, frozenset[str]], ...] = (
    ("Two-wheeler", TWO_WHEELER),
    ("Three-wheeler", THREE_WHEELER),
    ("Four-wheeler", FOUR_WHEELER),
    ("Bus", BUS),
    ("Goods", GOODS),
)


def _group_for(vclass: str) -> str:
    for label, members in _CLASS_GROUPS:
        if vclass in members:
            return label
    return "Other"


class StateVahanRow(BaseModel):
    lgd_state_code: int
    state: str
    districts: int
    ev_total: int
    growth_pct: float | None


class DistrictVahanRow(BaseModel):
    lgd_district_code: int | None
    district: str
    state: str
    ev_total: int
    growth_pct: float | None


class ClassRow(BaseModel):
    group: str
    ev_total: int


class VahanOut(BaseModel):
    checked_at: dt.datetime
    #: The capture this whole page reflects. None = nothing ingested yet.
    snapshot_date: dt.date | None
    #: Every window in the latest snapshot, e.g. ["2023","2024","2025"].
    periods: list[str]
    #: The window the totals below are for - the newest calendar year present.
    display_period: str | None
    total_rows: int
    by_state: list[StateVahanRow]
    top_districts: list[DistrictVahanRow]
    by_class: list[ClassRow]


def _year_periods(periods: list[str]) -> list[str]:
    return sorted(p for p in periods if p.isdigit())


@router.get("/vahan", response_model=VahanOut)
def vahan(session: Session = Depends(get_session), limit: int = 12) -> VahanOut:
    checked = dt.datetime.now(dt.UTC)
    total_rows = session.execute(select(func.count()).select_from(VahanEvRegistration)).scalar_one()

    latest = session.execute(
        select(func.max(VahanEvRegistration.snapshot_date))
    ).scalar_one_or_none()
    if latest is None:
        return VahanOut(
            checked_at=checked,
            snapshot_date=None,
            periods=[],
            display_period=None,
            total_rows=0,
            by_state=[],
            top_districts=[],
            by_class=[],
        )

    periods = sorted(
        str(p)
        for p in session.execute(
            select(VahanEvRegistration.period)
            .where(VahanEvRegistration.snapshot_date == latest)
            .distinct()
        )
        .scalars()
        .all()
    )
    years = _year_periods(periods)
    display_period = years[-1] if years else (periods[-1] if periods else None)

    # --- district & state EV totals per period, from the TOTAL rows -----------
    # Summed across fuels (ELECTRIC(BOV) + PURE EV), so one number per place/year.
    total_rows_q = session.execute(
        select(
            VahanEvRegistration.lgd_district_code,
            VahanEvRegistration.lgd_state_code,
            VahanEvRegistration.period,
            func.sum(VahanEvRegistration.count),
            District.name,
            State.name,
        )
        .outerjoin(District, District.lgd_district_code == VahanEvRegistration.lgd_district_code)
        .join(State, State.lgd_state_code == VahanEvRegistration.lgd_state_code)
        .where(
            VahanEvRegistration.snapshot_date == latest,
            VahanEvRegistration.vehicle_class == TOTAL_CLASS,
        )
        .group_by(
            VahanEvRegistration.lgd_district_code,
            VahanEvRegistration.lgd_state_code,
            VahanEvRegistration.period,
            District.name,
            State.name,
        )
    ).all()

    # district_code -> {period: ev_total}; plus names
    d_by_year: dict[int | None, dict[str, int]] = defaultdict(dict)
    d_name: dict[int | None, str] = {}
    d_state: dict[int | None, str] = {}
    s_by_year: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    s_name: dict[int, str] = {}
    s_districts: dict[int, set[int | None]] = defaultdict(set)

    for dcode, scode, period, count, dname, sname in total_rows_q:
        c = int(count or 0)
        d_by_year[dcode][str(period)] = c
        d_name[dcode] = str(dname) if dname is not None else "(unplaced)"
        d_state[dcode] = str(sname)
        if scode is not None:
            s_by_year[int(scode)][str(period)] += c
            s_name[int(scode)] = str(sname)
            s_districts[int(scode)].add(dcode)

    def total_for(by_year: dict[str, int]) -> int:
        if display_period is not None and display_period in by_year:
            return by_year[display_period]
        return max(by_year.values()) if by_year else 0

    by_state = sorted(
        (
            StateVahanRow(
                lgd_state_code=scode,
                state=s_name[scode],
                districts=len([d for d in s_districts[scode] if d is not None]),
                ev_total=total_for(dict(years_map)),
                growth_pct=annual_growth(dict(years_map)),
            )
            for scode, years_map in s_by_year.items()
        ),
        key=lambda r: r.ev_total,
        reverse=True,
    )

    top_districts = sorted(
        (
            DistrictVahanRow(
                lgd_district_code=dcode,
                district=d_name[dcode],
                state=d_state[dcode],
                ev_total=total_for(by_year),
                growth_pct=annual_growth(by_year),
            )
            for dcode, by_year in d_by_year.items()
        ),
        key=lambda r: r.ev_total,
        reverse=True,
    )[:limit]

    # --- vehicle-class split for the display period ---------------------------
    by_class: list[ClassRow] = []
    if display_period is not None:
        class_rows = session.execute(
            select(VahanEvRegistration.vehicle_class, func.sum(VahanEvRegistration.count))
            .where(
                VahanEvRegistration.snapshot_date == latest,
                VahanEvRegistration.period == display_period,
                VahanEvRegistration.vehicle_class != TOTAL_CLASS,
            )
            .group_by(VahanEvRegistration.vehicle_class)
        ).all()
        grouped: dict[str, int] = defaultdict(int)
        for vclass, count in class_rows:
            grouped[_group_for(str(vclass))] += int(count or 0)
        order = [g for g, _ in _CLASS_GROUPS] + ["Other"]
        by_class = [ClassRow(group=g, ev_total=grouped[g]) for g in order if grouped.get(g)]

    return VahanOut(
        checked_at=checked,
        snapshot_date=latest,
        periods=periods,
        display_period=display_period,
        total_rows=int(total_rows),
        by_state=by_state,
        top_districts=top_districts,
        by_class=by_class,
    )


# --- month by month ---------------------------------------------------------


class MonthPoint(BaseModel):
    #: "YYYY-MM"
    month: str
    evs: int
    #: The month was still running when it was read, so the count is short.
    partial: bool


class MonthlyState(BaseModel):
    lgd_state_code: int
    state: str
    months: list[MonthPoint]
    last_12: int
    prior_12: int
    growth_pct: float | None


class LabelCount(BaseModel):
    label: str
    evs: int


class MonthlyDistrict(BaseModel):
    district: str
    state: str
    last_12: int
    prior_12: int
    growth_pct: float | None


class VahanMonthlyOut(BaseModel):
    #: When VAHAN was last read month by month. None = nothing loaded.
    snapshot_date: dt.date | None
    #: The twelve full months the totals cover, "YYYY-MM". None when fewer than
    #: twelve full months are held.
    first_month: str | None
    last_month: str | None
    states: list[MonthlyState]
    categories: list[LabelCount]
    makers: list[LabelCount]
    districts: list[MonthlyDistrict]


def _months_before(month: dt.date, n: int) -> dt.date:
    index = month.year * 12 + month.month - 1 - n
    return dt.date(index // 12, index % 12 + 1, 1)


def _growth(last: int, prior: int) -> float | None:
    return round((last / prior - 1) * 100, 1) if prior > 0 else None


@router.get("/vahan/monthly", response_model=VahanMonthlyOut)
def vahan_monthly(session: Session = Depends(get_session)) -> VahanMonthlyOut:
    """Month-wise registrations, each month from its newest reading.

    A monthly read covers only the current year, so the newest snapshot alone
    would lose the earlier years. The month a snapshot was taken in was still
    running: it is shown, marked partial, and left out of every total.
    """
    m = VahanMonthlyRegistration
    newest = (
        select(
            m.breakdown,
            m.month,
            m.lgd_state_code,
            m.lgd_district_code,
            func.max(m.snapshot_date).label("snap"),
        )
        .group_by(m.breakdown, m.month, m.lgd_state_code, m.lgd_district_code)
        .subquery()
    )
    current = (m.breakdown == newest.c.breakdown) & (m.month == newest.c.month)
    current &= m.snapshot_date == newest.c.snap
    # Per place, so a district whose latest reading was withdrawn falls back to
    # its earlier one instead of vanishing. A maker row has no district.
    current &= m.lgd_state_code == newest.c.lgd_state_code
    current &= m.lgd_district_code.is_not_distinct_from(newest.c.lgd_district_code)

    by_state = session.execute(
        select(m.lgd_state_code, State.name, m.month, func.max(newest.c.snap), func.sum(m.count))
        .join(newest, current)
        .join(State, State.lgd_state_code == m.lgd_state_code)
        .where(m.breakdown == "vehicle_category")
        .group_by(m.lgd_state_code, State.name, m.month)
        .order_by(m.month)
    ).all()
    # Months that have not happened yet are stored as zeros by a yearly read.
    points = [r for r in by_state if r[2] <= r[3].replace(day=1)]
    if not points:
        return VahanMonthlyOut(
            snapshot_date=None,
            first_month=None,
            last_month=None,
            states=[],
            categories=[],
            makers=[],
            districts=[],
        )

    def partial(month: dt.date, snap: dt.date) -> bool:
        return month == snap.replace(day=1)

    end = max((r[2] for r in points if not partial(r[2], r[3])), default=None)
    held = {r[2] for r in points}
    start = None if end is None else _months_before(end, 11)
    prior_start = None if end is None else _months_before(end, 23)
    if end is None or start not in held:
        start = prior_start = end = None

    counts: dict[int, dict[dt.date, tuple[int, bool]]] = defaultdict(dict)
    names: dict[int, str] = {}
    for code, name, month, snap, evs in points:
        counts[int(code)][month] = (int(evs or 0), partial(month, snap))
        names[int(code)] = str(name)

    states = []
    for code, months in counts.items():
        last = prior = 0
        if start is not None and prior_start is not None and end is not None:
            last = sum(n for k, (n, _) in months.items() if start <= k <= end)
            if prior_start in months:
                prior = sum(n for k, (n, _) in months.items() if prior_start <= k < start)
        states.append(
            MonthlyState(
                lgd_state_code=code,
                state=names[code],
                months=[
                    MonthPoint(month=f"{k:%Y-%m}", evs=n, partial=p)
                    for k, (n, p) in sorted(months.items())
                ],
                last_12=last,
                prior_12=prior,
                growth_pct=_growth(last, prior),
            )
        )

    categories: list[LabelCount] = []
    makers: list[LabelCount] = []
    districts: list[MonthlyDistrict] = []
    if start is not None and prior_start is not None and end is not None:

        def top(breakdown: str, limit: int) -> list[LabelCount]:
            total = func.sum(m.count)
            rows = session.execute(
                select(m.label, total)
                .join(newest, current)
                .where(m.breakdown == breakdown, m.month >= start, m.month <= end)
                .group_by(m.label)
                .having(total > 0)
                .order_by(total.desc())
                .limit(limit)
            ).all()
            return [LabelCount(label=str(label), evs=int(n)) for label, n in rows]

        categories, makers = top("vehicle_category", 20), top("maker", 15)
        last_sum = func.sum(case((m.month >= start, m.count), else_=0))
        prior_sum = func.sum(case((m.month < start, m.count), else_=0))
        rows = session.execute(
            select(District.name, State.name, last_sum, prior_sum)
            .join(newest, current)
            .join(District, District.lgd_district_code == m.lgd_district_code)
            .join(State, State.lgd_state_code == m.lgd_state_code)
            .where(m.breakdown == "vehicle_category", m.month >= prior_start, m.month <= end)
            .group_by(District.name, State.name)
            .order_by(last_sum.desc())
        ).all()
        full_prior = prior_start in held
        districts = [
            MonthlyDistrict(
                district=str(d),
                state=str(s),
                last_12=int(last),
                prior_12=int(prior) if full_prior else 0,
                growth_pct=_growth(int(last), int(prior)) if full_prior else None,
            )
            for d, s, last, prior in rows
        ]

    return VahanMonthlyOut(
        snapshot_date=max(r[3] for r in points),
        first_month=None if start is None else f"{start:%Y-%m}",
        last_month=None if end is None else f"{end:%Y-%m}",
        states=sorted(states, key=lambda s: s.last_12, reverse=True),
        categories=categories,
        makers=makers,
        districts=districts,
    )
