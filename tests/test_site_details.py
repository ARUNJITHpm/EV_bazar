"""The customer details link: the token, the append-only answers, and the report rows.

Owner's call, 2026-12-06: gate width, parking, plot size, rent, lighting,
signal and a second way in come from the customer through a private link.
What is pinned here: a link reaches exactly one site and cannot be forged,
"I don't know" stays "not assessed" in the report, an answer is printed as
customer-stated (never as a survey reading), and a stated rent moves the
money exactly as if the spec had carried it.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from dataclasses import replace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.internal import details as details_api
from app.db import get_session
from app.domain.demand.synthetic import load_weights
from app.domain.report.assemble import assemble_report
from app.domain.report.payload import ReportPayload
from app.domain.report.site_details import (
    CustomerDetails,
    details_token,
    latest_details,
    save_details,
    site_for_token,
)
from app.models import Base
from app.models.site_details import SiteDetails
from tests.test_report_pipeline import COMPETITORS, POIS, PRESENCE, ROADS, SPEC
from tests.test_report_pipeline import session as session  # noqa: F401 - fixture

SECRET = "test-secret"
SITE = uuid.UUID("12345678-1234-5678-1234-567812345678")
ON = dt.date(2026, 12, 6)


# --- the link -----------------------------------------------------------------


def test_a_token_leads_back_to_its_own_site() -> None:
    assert site_for_token(SECRET, details_token(SECRET, SITE)) == SITE


@pytest.mark.parametrize(
    "token",
    [
        "",
        "not-a-token",
        f"{SITE.hex}.",
        f"{SITE.hex}.AAAAAAAAAAAAAAAA",
        f"{uuid.uuid4().hex}.{details_token(SECRET, SITE).split('.')[1]}",
    ],
)
def test_a_forged_or_mangled_token_reaches_no_site(token: str) -> None:
    assert site_for_token(SECRET, token) is None


def test_a_token_from_another_secret_is_refused() -> None:
    assert site_for_token(SECRET, details_token("other-secret", SITE)) is None


# --- the table ----------------------------------------------------------------


@pytest.fixture
def db() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[SiteDetails.__table__])  # type: ignore[list-item]
    with Session(engine) as s:
        yield s


def test_a_correction_is_a_new_row_and_the_latest_wins(db: Session) -> None:
    first = save_details(db, SITE, {"entry_exit_width_m": 4.0})
    first.submitted_at = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
    second = save_details(db, SITE, {"entry_exit_width_m": 6.5, "night_lit": True})
    second.submitted_at = dt.datetime(2026, 12, 5, tzinfo=dt.UTC)
    db.flush()

    assert db.query(SiteDetails).count() == 2
    latest = latest_details(db, SITE)
    assert latest is not None
    assert latest.entry_exit_width_m == 6.5
    assert latest.night_lit is True
    assert latest.submitted_on == dt.date(2026, 12, 5)


def test_owning_the_land_drops_a_rent_sent_alongside_it(db: Session) -> None:
    row = save_details(db, SITE, {"owns_land": True, "rent_paise_per_month": 1_500_000})
    assert row.rent_paise_per_month is None


def test_no_answers_means_no_details(db: Session) -> None:
    assert latest_details(db, SITE) is None


# --- the report ---------------------------------------------------------------


def _payload(session: Session, details: CustomerDetails | None, **spec: object) -> ReportPayload:
    return assemble_report(
        session,
        replace(SPEC, details=details, **spec),  # type: ignore[arg-type]
        load_weights(),
        roads=ROADS,
        pois=POIS,
        competitors=COMPETITORS,
        presence=PRESENCE,
    ).payload


def _fact(payload: ReportPayload, label: str) -> tuple[str, str, bool, str | None]:
    fact = next(f for f in payload.site_facts if f.label == label)
    return fact.value, fact.source, fact.unverified, fact.direction


def test_without_answers_the_customer_rows_stay_not_assessed(session: Session) -> None:  # noqa: F811
    payload = _payload(session, None)
    for label in ("Entry and exit width", "Plot area", "Night lighting", "Sub-road access"):
        value, _, unverified, _ = _fact(payload, label)
        assert value == "not assessed"
        assert unverified


def test_each_answer_becomes_a_customer_stated_row(session: Session) -> None:  # noqa: F811
    stated = CustomerDetails(
        submitted_on=ON,
        entry_exit_width_m=7.0,
        parking_spaces=1,
        plot_area_m2=250.0,
        night_lit=False,
        signal_good=True,
        second_entrance=True,
    )
    payload = _payload(session, stated)
    source = "customer-stated · 2026-12-06"

    assert _fact(payload, "Entry and exit width") == ("7 m", source, False, "favours")
    assert _fact(payload, "Plot area") == ("250 m²", source, False, "against")
    assert _fact(payload, "Night lighting") == ("Not lit at night", source, False, "against")
    assert _fact(payload, "Sub-road access")[3] == "favours"
    assert _fact(payload, "Mobile network coverage")[3] == "favours"
    # One space for two chargers: fewer than the bays it has to serve.
    assert _fact(payload, "Parking bays")[3] == "against"


def test_a_partial_answer_leaves_the_rest_not_assessed(session: Session) -> None:  # noqa: F811
    payload = _payload(session, CustomerDetails(submitted_on=ON, plot_area_m2=900.0))
    assert _fact(payload, "Plot area")[0] == "900 m²"
    assert _fact(payload, "Entry and exit width")[0] == "not assessed"


def test_a_stated_rent_moves_the_money_exactly_as_the_spec_would(session: Session) -> None:  # noqa: F811
    owned = _payload(session, CustomerDetails(submitted_on=ON, owns_land=True))
    rent_free = _payload(session, None, rent_paise_per_month=0)
    assumed = _payload(session, None)

    assert owned.financials == rent_free.financials
    assert owned.financials != assumed.financials
    value, source, unverified, _ = _fact(owned, "Land or lease cost")
    assert value == "owner-occupied — no rent"
    assert source.startswith("customer-stated")
    assert not unverified


def test_a_stated_monthly_rent_is_printed_as_given(session: Session) -> None:  # noqa: F811
    payload = _payload(session, CustomerDetails(submitted_on=ON, rent_paise_per_month=2_500_000))
    assert _fact(payload, "Land or lease cost")[0] == "₹25,000/month"


# --- the API ------------------------------------------------------------------


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("OWNER_SUBMIT_LIMIT_PER_HOUR", "0")
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine, tables=[SiteDetails.__table__])  # type: ignore[list-item]
    app = FastAPI()
    app.include_router(details_api.router)

    def _session() -> Iterator[Session]:
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_session] = _session
    with TestClient(app) as c:
        yield c
    engine.dispose()


def test_a_bad_link_is_a_404_not_an_error(client: TestClient) -> None:
    assert client.get("/details/nonsense").status_code == 404
    forged = f"{SITE.hex}.AAAAAAAAAAAAAAAA"
    assert client.post(f"/details/{forged}", json={"night_lit": True}).status_code == 404


def test_an_empty_form_is_refused(client: TestClient) -> None:
    token = details_token(details_api._DEV_SECRET, SITE)
    assert client.post(f"/details/{token}", json={}).status_code == 422


def test_an_impossible_answer_is_refused(client: TestClient) -> None:
    token = details_token(details_api._DEV_SECRET, SITE)
    assert client.post(f"/details/{token}", json={"entry_exit_width_m": -2}).status_code == 422
