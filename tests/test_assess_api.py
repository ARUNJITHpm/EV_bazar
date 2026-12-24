"""POST /assess: which tariff prices a pin, and what is kept from the answers.

``sites`` needs PostGIS, so the pin's geography and its row are stubbed; the
tariff choice, the saved answers and the response are the real thing.
"""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.internal import assess as api
from app.config import Settings, get_settings
from app.db import get_session
from app.domain.report.site_answers import latest_answers
from app.domain.resolution import sites
from app.domain.resolution.geography import Confidence, Method
from app.models import Base, ElectricityTariff, SiteAnswers

SITE = uuid.UUID("12345678-1234-5678-1234-567812345678")
PIN = {"lat": 9.98, "lng": 76.28}


def _tariff(category: str, paise: int, start: dt.date) -> ElectricityTariff:
    return ElectricityTariff(
        lgd_state_code=32,
        discom="D",
        consumer_category=category,
        ev_specific=True,
        energy_paise_per_kwh=paise,
        effective_from=start,
        order_number="X",
        source_pdf="x.pdf",
    )


@pytest.fixture
def db() -> Iterator[Session]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(
        engine,
        tables=[ElectricityTariff.__table__, SiteAnswers.__table__],  # type: ignore[list-item]
    )
    with Session(engine) as s:
        # The high-tension order is the newer of the two, as in Kerala.
        s.add(_tariff("LT-X EV", 715, dt.date(2024, 12, 5)))
        s.add(_tariff("HT-VI EV", 700, dt.date(2025, 4, 1)))
        s.commit()
        yield s


@pytest.fixture
def tier() -> dict[str, int]:
    return {"tier": 2}


@pytest.fixture
def client(
    db: Session, tier: dict[str, int], monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    district = SimpleNamespace(
        lgd_state_code=32, lgd_district_code=555, name="Ernakulam", state_name="KERALA"
    )
    monkeypatch.setattr(
        api,
        "resolve",
        lambda *_: SimpleNamespace(
            district=district,
            pincode_at_point=[],
            confidence=Confidence.HIGH,
            method=Method.CONTAINED,
            boundary_ambiguous=False,
            reasons=(),
        ),
    )
    monkeypatch.setattr(
        api, "state_tier", lambda *_: SimpleNamespace(tier=tier["tier"], why="because")
    )
    row = SimpleNamespace(site_id=SITE, requests=0)

    def upsert(*_: object, new_request: bool = True, **__: object) -> SimpleNamespace:
        row.requests += new_request
        return row

    monkeypatch.setattr(api, "upsert_site", upsert)
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[get_session] = lambda: db
    app.dependency_overrides[get_settings] = lambda: Settings(
        _env_file=None, whatsapp_number="919812345678"
    )
    with TestClient(app) as c:
        yield c


def test_a_small_site_pays_the_low_tension_rate(client: TestClient) -> None:
    small = client.post("/assess", json=PIN | {"space": "small"}).json()["teaser"]
    large = client.post("/assess", json=PIN | {"space": "large"}).json()["teaser"]
    assert (small["sanctioned_kva"], small["energy_tariff_paise_per_kwh"]) == (93.3, 715)
    assert (large["sanctioned_kva"], large["energy_tariff_paise_per_kwh"]) == (280.0, 700)


def test_answers_given_after_the_pin_was_saved_are_kept(client: TestClient, db: Session) -> None:
    client.post("/assess", json=PIN)
    assert db.query(SiteAnswers).count() == 0
    client.post("/assess", json=PIN | {"space": "small", "intent": "earn"})
    client.post("/assess", json=PIN | {"space": "large", "transformer_kva": 250})
    assert db.query(SiteAnswers).count() == 2
    latest = latest_answers(db, [SITE])[SITE]
    assert (latest.space, latest.transformer_kva, latest.intent) == ("large", 250, None)


def test_one_visit_counts_once(client: TestClient) -> None:
    client.post("/assess", json=PIN)
    client.post("/assess", json=PIN | {"space": "small"})
    # Went back and changed an answer: still the same visit.
    assert client.post("/assess", json=PIN | {"space": "large"}).json()["requests"] == 1
    assert client.post("/assess", json=PIN).json()["requests"] == 2


def test_only_a_new_visit_raises_the_saved_count(monkeypatch: pytest.MonkeyPatch) -> None:
    saved = SimpleNamespace(requests=1)
    monkeypatch.setattr(sites, "get_site", lambda *_: saved)
    session: Any = SimpleNamespace(flush=lambda: None)
    for new, expected in ((False, 1), (True, 2)):
        sites.upsert_site(
            session,
            raw_input="p",
            normalised_input="p",
            facts=sites.SiteFacts(),
            new_request=new,
        )
        assert saved.requests == expected


def test_the_bar_that_repays_the_build_reaches_the_customer(client: TestClient) -> None:
    t = client.post("/assess", json=PIN | {"space": "small"}).json()["teaser"]
    assert t["build_cost_paise"] == 182_000_000
    assert t["full_cost_kwh_day"] > t["breakeven_kwh_day"]
    table = t["what_if"]
    assert len(table["full_cost_kwh_day"]) == len(table["kwh_day"]) == len(table["rents_paise"])


def test_a_waitlisted_customer_can_ask_to_be_told(client: TestClient, tier: dict[str, int]) -> None:
    tier["tier"] = 3
    out = client.post("/assess", json=PIN).json()
    assert out["waitlisted"] is True and out["teaser"] is None
    assert out["waitlist_whatsapp"] == "919812345678"
    assert out["full_report"] is None
