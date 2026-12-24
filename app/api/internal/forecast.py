"""How the forecast works, what it was tested on, and what comes next. PART C.

The numbers are the private ones from ``demand_models``, so this must stay on
the ``guarded`` router; nothing public serves them. The words are here, the
numbers never are.
"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_session
from app.domain.demand.usage import MODEL_VERSION, model_from_params
from app.models.demand_model import DemandModel
from app.models.predictions import Prediction
from app.models.report import Report

router = APIRouter()


class SizeOut(BaseModel):
    box_kw: float
    low: float
    middle: float
    high: float
    chargers: int
    removed: int


class ModelOut(BaseModel):
    version: str
    fitted_at: dt.datetime
    first_month: str
    last_month: str
    first_year_share_pct: int
    sizes: list[SizeOut]
    #: Share of hidden chargers whose real sales fell inside the range.
    inside_pct: int
    #: Average miss on hidden areas, kWh a day; and the miss if every charger
    #: were given one average instead.
    error: float | None
    plain_error: float | None
    #: Named only here, behind the login.
    suppliers: list[str]


class PredictionCount(BaseModel):
    model_version: str
    made: int
    checked_against_reality: int


Owner = Literal["you", "code", "both"]
When = Literal["now", "next", "later"]


class PlanItem(BaseModel):
    when: When
    title: str
    why: str
    who: Owner
    done: bool = False


class ForecastOut(BaseModel):
    model: ModelOut | None
    predictions: list[PredictionCount]
    customer_reports: int
    plan: list[PlanItem]


def build_plan(*, whatsapp: bool, customer_reports: int, checked: int) -> list[PlanItem]:
    """What comes next, in order. ``done`` is read from the live system where
    it can be; the rest only a person can confirm."""
    return [
        PlanItem(
            when="now",
            who="you",
            title="Finish the paperwork for the usage data",
            why="The forecast rests on it. Ask for the list of chargers that were down or "
            "removed too, with dates.",
        ),
        PlanItem(
            when="now",
            who="you",
            title="Review the disclosure page of the report",
            why="Section 12 says what we earn and from whom. Read it line by line before the "
            "first report is sold.",
        ),
        PlanItem(
            when="now",
            who="you",
            title="Check one real electricity bill from an EV station",
            why="Electricity duty is set to zero, but Kerala's duty law points to 10%, which "
            "would raise every Kerala breakeven. One bill settles it.",
        ),
        PlanItem(
            when="now",
            who="you",
            title="Set the WhatsApp number",
            why="The 'Get full report' button stays hidden until it is set.",
            done=whatsapp,
        ),
        PlanItem(
            when="now",
            who="both",
            title="Send the first customer report",
            why="Drafted by script, read by a person, then published.",
            done=customer_reports > 0,
        ),
        PlanItem(
            when="next",
            who="both",
            title="Learn why some chargers stopped selling",
            why="They were left out of the forecast, so no report may say a plain Build. The "
            "down and removed list would let us count that risk instead.",
        ),
        PlanItem(
            when="next",
            who="code",
            title="Test the forecast on new months",
            why="The months after the fit are ones it has never seen. That is its first real exam.",
            done=checked > 0,
        ),
        PlanItem(
            when="next",
            who="code",
            title="Retest roads, amenities, rivals and EV counts",
            why="None improved the forecast so far, with few sites to learn from. More stations "
            "may change that, and each must earn its place.",
        ),
        PlanItem(
            when="next",
            who="you",
            title="Ask other operators for permission",
            why="More networks means more sites and more places. Their feeds stay paused until "
            "they agree.",
        ),
        PlanItem(
            when="later",
            who="both",
            title="A tested forecast for Tamil Nadu",
            why="Reports there show Kerala's range, marked 'not tested here'. It needs real usage "
            "from Tamil Nadu stations.",
        ),
        PlanItem(
            when="later",
            who="both",
            title="More charger sizes and bigger stations",
            why="Only one charger of 30 or 60 kW is supported. Larger sites need their own data.",
        ),
        PlanItem(
            when="later",
            who="code",
            title="Learn from station owners' own bills",
            why="Owners can already upload bills. Enough of them would check the forecast and "
            "widen it beyond one source.",
        ),
        PlanItem(
            when="later",
            who="both",
            title="The rest of India, state by state",
            why="Each state needs its power tariff, its EV counts and some measured usage before "
            "we can say anything honest there.",
        ),
    ]


@router.get("/forecast", response_model=ForecastOut)
def forecast(
    session: Session = Depends(get_session), settings: Settings = Depends(get_settings)
) -> ForecastOut:
    row = session.execute(
        select(DemandModel.params, DemandModel.fitted_at)
        .where(DemandModel.model_version == MODEL_VERSION)
        .order_by(DemandModel.id.desc())
        .limit(1)
    ).first()
    model = None
    if row is not None:
        m = model_from_params(row.params)
        holdout = row.params["holdout"]
        model = ModelOut(
            version=m.model_version,
            fitted_at=row.fitted_at,
            first_month=m.window[0],
            last_month=m.window[1],
            first_year_share_pct=round(m.ramp[0] * 100),
            sizes=[
                SizeOut(
                    box_kw=c.box_kw,
                    low=c.p10,
                    middle=c.p50,
                    high=c.p90,
                    chargers=c.chargers,
                    removed=c.removed,
                )
                for c in m.classes
            ],
            inside_pct=round(m.inside_share * 100),
            error=holdout.get("error"),
            plain_error=holdout.get("plain_error"),
            suppliers=list(m.suppliers),
        )
    counts = session.execute(
        select(Prediction.model_version, func.count(), func.count(Prediction.actual_kwh))
        .group_by(Prediction.model_version)
        .order_by(Prediction.model_version)
    ).all()
    customer = session.execute(
        select(func.count()).select_from(Report).where(Report.model_version == MODEL_VERSION)
    ).scalar_one()
    return ForecastOut(
        model=model,
        predictions=[
            PredictionCount(model_version=v, made=n, checked_against_reality=k)
            for v, n, k in counts
        ],
        customer_reports=customer,
        plan=build_plan(
            whatsapp=settings.whatsapp_number is not None,
            customer_reports=customer,
            checked=sum(k for v, _, k in counts if v == MODEL_VERSION),
        ),
    )
