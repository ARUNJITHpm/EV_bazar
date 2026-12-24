"""The customer details link - owner's call, 2026-12-06.

Two routers, on the two sides of the access boundary:

* ``router`` (OPEN, rate-limited): ``GET/POST /details/{token}``. The customer
  holds no login; the signed token in the link IS the permission, and it only
  ever reaches one site.
* ``console_router`` (GUARDED): ``GET /console/details`` lists recent customer
  pins with the link to send each one and what they have answered so far.

Handlers stay thin (AGENTS.md rule 8): the token, the table and the report's
use of the answers all live in ``domain/report/site_details.py``.
"""

from __future__ import annotations

import datetime as dt
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.internal.ratelimit import owner_submit_limit
from app.config import Settings, get_settings
from app.db import get_session
from app.domain.report.site_answers import latest_answers
from app.domain.report.site_details import (
    ANSWER_FIELDS,
    CustomerDetails,
    details_token,
    latest_details,
    save_details,
    site_for_token,
)
from app.models.reference import District
from app.models.site import Site
from app.models.site_details import SiteDetails

router = APIRouter()
console_router = APIRouter()

#: Local development only. Production refuses to mint or read a link without
#: a real secret, the same rule the owner sign-in follows.
_DEV_SECRET = "dev-only-details-link-secret"


def _secret(settings: Settings) -> str:
    secret = settings.owner_session_secret or settings.console_secret_key
    if secret:
        return secret
    if settings.env == "prod":
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Details links are not set up.")
    return _DEV_SECRET


class DetailsIn(BaseModel):
    """Every answer optional: "I don't know" is sent as null."""

    entry_exit_width_m: float | None = Field(default=None, gt=0, le=100)
    parking_spaces: int | None = Field(default=None, ge=0, le=1_000)
    plot_area_m2: float | None = Field(default=None, gt=0, le=1_000_000)
    owns_land: bool | None = None
    #: Money in paise (AGENTS.md). Up to ₹1 crore a month.
    rent_paise_per_month: int | None = Field(default=None, ge=0, le=1_000_000_000)
    night_lit: bool | None = None
    signal_good: bool | None = None
    second_entrance: bool | None = None

    @model_validator(mode="after")
    def _something_answered(self) -> DetailsIn:
        if all(getattr(self, name) is None for name in ANSWER_FIELDS):
            raise ValueError("Answer at least one question.")
        return self


class DetailsAnswers(BaseModel):
    submitted_on: dt.date
    entry_exit_width_m: float | None
    parking_spaces: int | None
    plot_area_m2: float | None
    owns_land: bool | None
    rent_paise_per_month: int | None
    night_lit: bool | None
    signal_good: bool | None
    second_entrance: bool | None


class DetailsView(BaseModel):
    #: "District, State" when the pin resolved to one; None otherwise.
    place: str | None
    answers: DetailsAnswers | None


class AssessmentAnswers(BaseModel):
    """From the public assessment; None on a field means it was skipped."""

    space: str | None
    transformer_kva: float | None
    transformer_distance_m: float | None
    intent: str | None

    model_config = ConfigDict(from_attributes=True)


class DetailsLead(BaseModel):
    site_id: uuid.UUID
    place: str | None
    lat: float | None
    lng: float | None
    requests: int
    last_requested_at: dt.datetime
    #: Path on this site, e.g. ``/details/<token>``; the console adds the origin.
    link: str
    answers: DetailsAnswers | None
    assessment: AssessmentAnswers | None


def _answers(details: CustomerDetails | None) -> DetailsAnswers | None:
    if details is None:
        return None
    return DetailsAnswers(
        submitted_on=details.submitted_on,
        **{name: getattr(details, name) for name in ANSWER_FIELDS},
    )


def _place(session: Session, site: Site) -> str | None:
    if site.lgd_district_code is None:
        return None
    district = session.get(District, site.lgd_district_code)
    return None if district is None else f"{district.name}, {district.state_name.title()}"


def _site(session: Session, settings: Settings, token: str) -> Site:
    site_id = site_for_token(_secret(settings), token)
    site = None if site_id is None else session.get(Site, site_id)
    if site is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This link is not valid.")
    return site


@router.get("/details/{token}", response_model=DetailsView)
def details_get(
    token: str,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> DetailsView:
    site = _site(session, settings, token)
    return DetailsView(
        place=_place(session, site), answers=_answers(latest_details(session, site.site_id))
    )


@router.post(
    "/details/{token}",
    response_model=DetailsView,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(owner_submit_limit)],
)
def details_post(
    token: str,
    body: DetailsIn,
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> DetailsView:
    site = _site(session, settings, token)
    save_details(session, site.site_id, body.model_dump())
    return DetailsView(
        place=_place(session, site), answers=_answers(latest_details(session, site.site_id))
    )


@console_router.get("/console/details", response_model=list[DetailsLead])
def details_leads(
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> list[DetailsLead]:
    """The 50 most recent customer pins, newest first, each with its link."""
    secret = _secret(settings)
    sites = session.scalars(
        select(Site)
        .where(Site.normalised_input.like("pin:%"))
        .order_by(Site.last_requested_at.desc())
        .limit(50)
    ).all()
    # Three reads for the whole list; asking per site took a round trip each.
    codes = {s.lgd_district_code for s in sites if s.lgd_district_code is not None}
    places = {
        code: f"{name}, {state.title()}"
        for code, name, state in session.execute(
            select(District.lgd_district_code, District.name, District.state_name).where(
                District.lgd_district_code.in_(codes)
            )
        )
    }
    answered = set(
        session.scalars(
            select(SiteDetails.site_id).where(SiteDetails.site_id.in_([s.site_id for s in sites]))
        )
    )
    assessed = latest_answers(session, [s.site_id for s in sites])
    return [
        DetailsLead(
            site_id=site.site_id,
            place=places.get(site.lgd_district_code or 0),
            lat=site.lat,
            lng=site.lng,
            requests=site.requests,
            last_requested_at=site.last_requested_at,
            link=f"/details/{details_token(secret, site.site_id)}",
            answers=_answers(latest_details(session, site.site_id))
            if site.site_id in answered
            else None,
            assessment=AssessmentAnswers.model_validate(assessed[site.site_id])
            if site.site_id in assessed
            else None,
        )
        for site in sites
    ]
