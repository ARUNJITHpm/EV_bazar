"""What went out and what it cost: stored reports, and paid API use. PART C.

Read-only. Guarded: mounted on the ``guarded`` router. The customer-facing
report itself is ``reports.py``; this only lists them.
"""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_session
from app.models.api_usage import ApiUsageEvent
from app.models.report import Report, ReportPdf

router = APIRouter()


class ReportRow(BaseModel):
    report_id: str
    created_at: dt.datetime
    name: str | None
    place: str | None
    demo: bool
    verdict: str | None
    model_version: str
    #: Shares of capacity, as the report prints them.
    breakeven: float | None
    low: float | None
    middle: float | None
    high: float | None
    pdf_archived: bool


@router.get("/console/reports", response_model=list[ReportRow])
def stored_reports(session: Session = Depends(get_session)) -> list[ReportRow]:
    """The newest 100. Only the fields shown leave the database: a payload is
    over 100 kB, and the transfer allowance is small."""
    p = Report.payload
    rows = session.execute(
        select(
            Report.report_id,
            Report.created_at,
            Report.model_version,
            p[("site", "name")].as_string(),
            p[("site", "line")].as_string(),
            p["demo"].as_boolean(),
            p[("verdict", "value")].as_string(),
            p[("breakeven", "utilisation")].as_float(),
            p[("predicted", "p10")].as_float(),
            p[("predicted", "p50")].as_float(),
            p[("predicted", "p90")].as_float(),
            select(ReportPdf.report_id).where(ReportPdf.report_id == Report.report_id).exists(),
        )
        .order_by(Report.created_at.desc())
        .limit(100)
    ).all()
    return [
        ReportRow(
            report_id=r[0],
            created_at=r[1],
            model_version=r[2],
            name=r[3],
            place=r[4],
            demo=bool(r[5]),
            verdict=r[6],
            breakeven=r[7],
            low=r[8],
            middle=r[9],
            high=r[10],
            pdf_archived=bool(r[11]),
        )
        for r in rows
    ]


class ProviderRow(BaseModel):
    provider: str
    #: A key is set on this server. The key itself is never returned.
    key_set: bool
    monthly_cap: int | None


class PaidUseRow(BaseModel):
    #: "YYYY-MM"
    month: str
    provider: str
    operation: str
    model: str | None
    calls: int
    cost_paise: int


class PaidUseOut(BaseModel):
    month: str
    providers: list[ProviderRow]
    rows: list[PaidUseRow]


@router.get("/spend", response_model=PaidUseOut)
def spend(
    session: Session = Depends(get_session), settings: Settings = Depends(get_settings)
) -> PaidUseOut:
    e = ApiUsageEvent
    rows = session.execute(
        select(
            e.billing_month,
            e.provider,
            e.operation,
            e.model,
            func.count(),
            func.coalesce(func.sum(e.cost_paise), 0),
        )
        .group_by(e.billing_month, e.provider, e.operation, e.model)
        .order_by(e.billing_month.desc(), e.provider, e.operation)
        .limit(200)
    ).all()
    return PaidUseOut(
        month=f"{dt.datetime.now(dt.UTC):%Y-%m}",
        providers=[
            ProviderRow(provider=name, key_set=cfg.enabled, monthly_cap=cfg.monthly_cap)
            for name, cfg in settings.paid_providers.items()
        ],
        rows=[
            PaidUseRow(
                month=f"{month:%Y-%m}",
                provider=provider,
                operation=operation,
                model=model,
                calls=int(calls),
                cost_paise=int(cost),
            )
            for month, provider, operation, model, calls, cost in rows
        ],
    )
