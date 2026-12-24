"""All data - every scraped or typed dataset, row by row. PART C.

The Data panel says which tables exist; this one opens them. Each dataset is a
fixed SELECT over named columns, so no caller can reach another table or
column: the request chooses a dataset by key, a page, a search word and a
state, and all of those are bound parameters.

Left out on purpose: station owners' own data (phone numbers, bills), and the
binary archives, which are megabytes each on a database with a small monthly
transfer allowance. Text cells are cut short for the same reason.

Read-only. Guarded: mounted on the ``guarded`` router.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_session

router = APIRouter()

PAGE = 50
CELL_CHARS = 160


@dataclass(frozen=True)
class Dataset:
    key: str
    title: str
    group: str
    what: str
    source: str
    #: FROM and joins. ``t`` is always the dataset's own table.
    from_sql: str
    #: (heading, SQL expression)
    columns: tuple[tuple[str, str], ...]
    #: Expressions the search word is matched against.
    search: tuple[str, ...]
    order_by: str
    #: Expression for "newest", shown in the list.
    newest: str | None = None
    #: LGD state code expression, when the rows belong to a state.
    state: str | None = None


_PLACE = (
    " LEFT JOIN districts d ON d.lgd_district_code = t.lgd_district_code"
    " LEFT JOIN states s ON s.lgd_state_code = t.lgd_state_code"
)

DATASETS: tuple[Dataset, ...] = (
    Dataset(
        "vahan-monthly",
        "EV registrations, month by month",
        "Vehicles (VAHAN)",
        "New EVs registered each month, per district and vehicle category, and per state "
        "and maker. A month read twice appears once per reading; the newest reading wins "
        "in our totals.",
        "VAHAN dashboard, read by the phone",
        "vahan_monthly_registrations t" + _PLACE,
        (
            ("Month", "t.month"),
            ("State", "s.name"),
            ("District", "d.name"),
            ("Split by", "t.breakdown"),
            ("Category or maker", "t.label"),
            ("EVs", "t.count"),
            ("Read on", "t.snapshot_date"),
        ),
        ("d.name", "t.label"),
        "t.snapshot_date DESC, t.month DESC, t.id",
        "t.snapshot_date",
        "t.lgd_state_code",
    ),
    Dataset(
        "vahan-yearly",
        "EV registrations, year by year",
        "Vehicles (VAHAN)",
        "New EVs registered each year, per district, fuel and vehicle class. The current "
        "year is a part year. TOTAL rows are the sum of the classes beside them.",
        "VAHAN dashboard, read by the phone",
        "vahan_ev_registrations t" + _PLACE,
        (
            ("Year", "t.period"),
            ("State", "s.name"),
            ("District", "d.name"),
            ("Fuel", "t.fuel_category"),
            ("Vehicle class", "t.vehicle_class"),
            ("EVs", "t.count"),
            ("Read on", "t.snapshot_date"),
        ),
        ("d.name", "t.vehicle_class"),
        "t.snapshot_date DESC, t.period DESC, t.id",
        "t.snapshot_date",
        "t.lgd_state_code",
    ),
    Dataset(
        "vahan-runs",
        "Phone scrape reports",
        "Vehicles (VAHAN)",
        "What the phone said while it was reading VAHAN: progress, and why each run stopped.",
        "The moto phone",
        "vahan_phone_status t",
        (
            ("Received", "t.received_at"),
            ("Event", "t.event"),
            ("Campaign", "t.campaign_id"),
            ("Status", "t.campaign_status"),
            ("Done", "t.done"),
            ("Of", "t.total"),
            ("Battery %", "t.battery_pct"),
            ("Stopped because", "t.stopped_because"),
        ),
        ("t.campaign_id", "t.event", "t.stopped_because"),
        "t.received_at DESC, t.id DESC",
        "t.received_at",
    ),
    Dataset(
        "stations",
        "Charging stations, as each source lists them",
        "Chargers",
        "Every station from every source, before duplicates are merged. Customer reports "
        "count only the Open Charge Map rows.",
        "Open Charge Map, GO EC, Zeon, Pulse, Tata Power",
        "competitor_stations t" + _PLACE,
        (
            ("Source", "t.source"),
            ("Station", "t.name"),
            ("Operator", "t.operator"),
            ("District", "d.name"),
            ("State", "s.name"),
            ("Max kW", "t.max_power_kw"),
            ("Points", "t.number_of_points"),
            ("Working", "t.is_operational"),
            ("Lat", "t.lat"),
            ("Lng", "t.lng"),
            ("Fetched", "t.fetched_at"),
        ),
        ("t.name", "t.operator", "d.name", "t.town", "t.source"),
        "t.fetched_at DESC, t.id",
        "t.fetched_at",
        "t.lgd_state_code",
    ),
    Dataset(
        "chargers",
        "Chargers and plugs, duplicates merged",
        "Chargers",
        "One row per plug, with its charger and station, after the same station from two "
        "sources was folded into one.",
        "Built from the station sources",
        "connectors t JOIN chargers c ON c.id = t.charger_id"
        " JOIN stations n ON n.id = c.station_id"
        " LEFT JOIN cpos o ON o.id = n.cpo_id"
        " LEFT JOIN districts d ON d.lgd_district_code = n.lgd_district_code"
        " LEFT JOIN states s ON s.lgd_state_code = n.lgd_state_code",
        (
            ("Station", "n.name"),
            ("Operator", "COALESCE(o.name, n.operator_raw)"),
            ("District", "d.name"),
            ("State", "s.name"),
            ("Current", "c.current_type"),
            ("Charger kW", "c.rated_power_kw"),
            ("Plug", "t.standard"),
            ("Plug kW", "t.max_power_kw"),
            ("Updated", "t.updated_at"),
        ),
        ("n.name", "o.name", "n.operator_raw", "d.name", "t.standard"),
        "t.id",
        "t.updated_at",
        "n.lgd_state_code",
    ),
    Dataset(
        "raw-scrapes",
        "Raw scraped records",
        "Chargers",
        "What each source returned, kept as it came. Long records are cut short here.",
        "The station sources",
        "scraped_records t LEFT JOIN data_sources x ON x.id = t.source_id",
        (
            ("Source", "x.name"),
            ("Their id", "t.source_key"),
            ("Scraped", "t.scraped_at"),
            ("Record", f"SUBSTR(CAST(t.payload AS TEXT), 1, {CELL_CHARS + 1})"),
        ),
        ("x.name", "t.source_key"),
        "t.scraped_at DESC, t.id",
        "t.scraped_at",
    ),
    Dataset(
        "cea",
        "Electricity sold to EV charging",
        "Electricity",
        "Units used by public chargers and other EV charging, per state and supplier, from "
        "the government's monthly report.",
        "Central Electricity Authority reports",
        "cea_ev_consumption t",
        (
            ("Report month", "t.report_month"),
            ("Covers", "t.span"),
            ("Level", "t.geography"),
            ("State", "t.state_name"),
            ("Supplier", "t.discom"),
            ("Public chargers, kWh", "t.pcs_kwh"),
            ("Other EV, kWh", "t.other_kwh"),
            ("Total, kWh", "t.total_kwh"),
        ),
        ("t.state_name", "t.discom"),
        "t.report_month DESC, t.id",
        "t.report_month",
        "t.lgd_state_code",
    ),
    Dataset(
        "tariffs",
        "EV electricity prices",
        "Electricity",
        "The price a charging station pays for power, typed by hand from the regulator's order.",
        "KSERC and TNERC orders",
        "electricity_tariffs t LEFT JOIN states s ON s.lgd_state_code = t.lgd_state_code",
        (
            ("State", "s.name"),
            ("Supplier", "t.discom"),
            ("Category", "t.consumer_category"),
            ("Energy, paise/kWh", "t.energy_paise_per_kwh"),
            ("Demand, paise/kVA/month", "t.demand_paise_per_kva_month"),
            ("From", "t.effective_from"),
            ("Until", "t.effective_to"),
            ("Order", "t.order_number"),
        ),
        ("s.name", "t.discom", "t.consumer_category"),
        "t.lgd_state_code, t.effective_from DESC",
        "t.effective_from",
        "t.lgd_state_code",
    ),
    Dataset(
        "pins",
        "Sites people asked about",
        "Our own records",
        "Every pin dropped on the assessment page.",
        "The website",
        "sites t" + _PLACE,
        (
            ("Last asked", "t.last_requested_at"),
            ("State", "s.name"),
            ("District", "d.name"),
            ("Lat", "t.lat"),
            ("Lng", "t.lng"),
            ("Times asked", "t.requests"),
            ("Data tier", "t.data_tier"),
        ),
        ("d.name", "s.name"),
        "t.last_requested_at DESC",
        "t.last_requested_at",
        "t.lgd_state_code",
    ),
    Dataset(
        "predictions",
        "Every prediction made",
        "Our own records",
        "The low, middle and high for each site we predicted, in kWh per plug per day. The "
        "real figure stays empty until we learn it.",
        "The report scripts",
        "predictions t",
        (
            ("Made", "t.predicted_at"),
            ("Model", "t.model_version"),
            ("Low", "t.predicted_p10"),
            ("Middle", "t.predicted_p50"),
            ("High", "t.predicted_p90"),
            ("Real", "t.actual_kwh"),
            ("Demo", "t.is_demo"),
        ),
        ("t.model_version",),
        "t.predicted_at DESC, t.id DESC",
        "t.predicted_at",
    ),
    Dataset(
        "refresh-runs",
        "Automatic refresh runs",
        "Our own records",
        "Each time a weekly or monthly job ran, and how it ended.",
        "The website's own worker",
        "data_refresh_events t",
        (
            ("When", "t.observed_at"),
            ("Job", "t.job"),
            ("Period", "t.period"),
            ("Attempt", "t.attempt"),
            ("Outcome", "t.outcome"),
        ),
        ("t.job", "t.outcome"),
        "t.observed_at DESC, t.id DESC",
        "t.observed_at",
    ),
)
BY_KEY = {d.key: d for d in DATASETS}

Cell = str | int | float | bool | None


class DatasetOut(BaseModel):
    key: str
    title: str
    group: str
    what: str
    source: str
    rows: int
    newest: str | None
    has_state: bool


class DatasetRows(BaseModel):
    key: str
    columns: list[str]
    rows: list[list[Cell]]
    total: int
    page: int
    pages: int


def _day(value: object) -> str | None:
    return None if value is None else str(value)[:10]


def _cell(value: object) -> Cell:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, dt.datetime):
        return value.isoformat(timespec="minutes")
    out = str(value)
    return out if len(out) <= CELL_CHARS else out[:CELL_CHARS] + "…"


@router.get("/explore", response_model=list[DatasetOut])
def datasets(session: Session = Depends(get_session)) -> list[DatasetOut]:
    """Every dataset with its size and newest date, in one query."""
    parts = []
    for d in DATASETS:
        table = d.from_sql.split(" ", 1)[0]
        newest = f"CAST(MAX({d.newest}) AS TEXT)" if d.newest else "NULL"
        parts.append(f"SELECT '{d.key}' AS k, COUNT(*) AS n, {newest} AS newest FROM {table} t")
    found = {
        k: (int(n), newest) for k, n, newest in session.execute(text(" UNION ALL ".join(parts)))
    }
    return [
        DatasetOut(
            key=d.key,
            title=d.title,
            group=d.group,
            what=d.what,
            source=d.source,
            rows=found[d.key][0],
            newest=_day(found[d.key][1]),
            has_state=d.state is not None,
        )
        for d in DATASETS
    ]


@router.get("/explore/{key}", response_model=DatasetRows)
def dataset_rows(
    key: str,
    q: str = Query("", max_length=80),
    state: int | None = None,
    page: int = Query(1, ge=1, le=100_000),
    session: Session = Depends(get_session),
) -> DatasetRows:
    d = BY_KEY.get(key)
    if d is None:
        raise HTTPException(404, "No such dataset.")

    where, params = [], {}
    if q.strip():
        # The search word is data: its own % and _ must not act as wildcards.
        word = q.strip().lower().replace("!", "!!").replace("%", "!%").replace("_", "!_")
        params["q"] = f"%{word}%"
        where.append("(" + " OR ".join(f"LOWER({c}) LIKE :q ESCAPE '!'" for c in d.search) + ")")
    if state is not None and d.state is not None:
        params["state"] = str(state)
        where.append(f"{d.state} = CAST(:state AS INTEGER)")
    clause = f" WHERE {' AND '.join(where)}" if where else ""

    total = int(
        session.execute(text(f"SELECT COUNT(*) FROM {d.from_sql}{clause}"), params).scalar_one()
    )  # noqa: S608
    chosen = ", ".join(f"{expr} AS c{i}" for i, (_, expr) in enumerate(d.columns))
    rows = session.execute(
        text(
            f"SELECT {chosen} FROM {d.from_sql}{clause}"  # noqa: S608
            f" ORDER BY {d.order_by} LIMIT {PAGE} OFFSET {(page - 1) * PAGE}"
        ),
        params,
    ).all()
    return DatasetRows(
        key=key,
        columns=[heading for heading, _ in d.columns],
        rows=[[_cell(v) for v in r] for r in rows],
        total=total,
        page=page,
        pages=max(1, -(-total // PAGE)),
    )
