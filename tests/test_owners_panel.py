"""Owners panel (CONSOLE_UPDATE_PLAN Step 5): counts only, never personal data.

Pinned: no phone number, station name, address or coordinate reaches the
response; bill images are weighed by their size column, never read; the
forecast check counts each bill against its band using the latest bill for the
month; and the panel sits behind the console login with no-store.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings, get_settings
from app.db import get_session
from app.domain.owner import console_summary
from app.domain.owner.console_summary import BillRow, ForecastRow, fold_band_check
from app.main import create_app
from app.models.base import Base
from app.models.owner import (
    OwnerAccount,
    OwnerBill,
    OwnerBillImage,
    OwnerConnectorRecord,
    OwnerForecastRecord,
    OwnerStationRecord,
)
from app.models.owner_grid import GRID_MODELS

TABLES = [
    m.__table__  # type: ignore[attr-defined]
    for m in (
        OwnerAccount,
        OwnerStationRecord,
        OwnerConnectorRecord,
        OwnerBillImage,
        OwnerBill,
        OwnerForecastRecord,
        *GRID_MODELS,
    )
]

NOW = dt.datetime(2026, 12, 21, 12, tzinfo=dt.UTC)
OLD = NOW - dt.timedelta(days=90)
RECENT = NOW - dt.timedelta(days=3)
PHONE = "+919876543210"
NAME = "Marine Drive Hub"
ADDRESS = "Shanmugham Road, Kochi"
JUL, AUG = dt.date(2026, 7, 1), dt.date(2026, 8, 1)


# --- the band check, pure ------------------------------------------------------------


def test_each_bill_is_judged_against_its_months_band() -> None:
    forecasts = [
        ForecastRow(1, JUL, 900, 1500),  # bill 1200: inside
        ForecastRow(1, AUG, 900, 1500),  # no bill yet: waiting
        ForecastRow(2, JUL, 2000, 3000),  # bill 1500: below
        ForecastRow(3, JUL, 100, 200),  # bill 400: above
    ]
    bills = [BillRow(1, 1, JUL, 1200), BillRow(2, 2, JUL, 1500), BillRow(3, 3, JUL, 400)]
    b = fold_band_check(forecasts, bills)
    assert (b.checked, b.inside, b.below, b.above, b.waiting) == (3, 1, 1, 1, 1)


def test_a_corrected_bill_counts_as_its_latest_row() -> None:
    forecasts = [ForecastRow(1, JUL, 900, 1500)]
    bills = [BillRow(9, 1, JUL, 1200), BillRow(4, 1, JUL, 5000)]  # id 9 is the correction
    assert fold_band_check(forecasts, bills).inside == 1


# --- the loader, against the real owner tables ------------------------------------------


@pytest.fixture
def db() -> Iterator[sessionmaker[Session]]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine, tables=TABLES)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


def seed(s: Session) -> None:
    old = OwnerAccount(phone=PHONE, password_hash="x", created_at=OLD, last_login_at=RECENT)
    new = OwnerAccount(phone="+919000000001", created_at=RECENT)
    s.add_all([old, new])
    s.flush()

    def station(account: int, state: str | None, created: dt.datetime) -> OwnerStationRecord:
        return OwnerStationRecord(
            account_id=account,
            name=NAME,
            address=ADDRESS,
            lat=9.9817,
            lng=76.2755,
            state_name=state,
            went_live=dt.date(2025, 1, 1),
            meter_type="separate",
            consent_aggregate=True,
            created_at=created,
        )

    a, b, c = (
        station(old.id, "Kerala", OLD),
        station(old.id, "Kerala", OLD),
        station(new.id, None, RECENT),
    )
    s.add_all([a, b, c])
    s.flush()
    image = OwnerBillImage(
        account_id=old.id,
        content_type="image/png",
        size_bytes=3 * 1_048_576,
        sha256="0" * 64,
        data=b"\x89PNG",
    )
    s.add(image)
    s.flush()
    s.add_all(
        [
            OwnerBill(station_id=a.id, period=JUL, kwh=1200, source="typed", created_at=OLD),
            OwnerBill(
                station_id=b.id,
                period=JUL,
                kwh=400,
                source="image",
                image_id=image.id,
                created_at=RECENT,
            ),
            OwnerForecastRecord(
                station_id=a.id,
                made_from=dt.date(2026, 6, 1),
                target_month=JUL,
                p10_kwh=900,
                p50_kwh=1100,
                p90_kwh=1500,
                model_version="owner_peer_v0",
                readings_used=3,
                created_at=OLD,
            ),
            OwnerForecastRecord(
                station_id=a.id,
                made_from=JUL,
                target_month=AUG,
                p10_kwh=900,
                p50_kwh=1100,
                p90_kwh=1500,
                model_version="owner_peer_v0",
                readings_used=4,
                created_at=RECENT,
            ),
        ]
    )
    s.commit()


def test_the_summary_counts_everything_it_shows(db: sessionmaker[Session]) -> None:
    with db() as s:
        seed(s)
        out = console_summary.load(s, NOW)
    assert (out.accounts, out.accounts_new_30d, out.accounts_active_30d) == (2, 1, 1)
    assert (out.stations, out.stations_new_30d, out.stations_without_bill) == (3, 1, 1)
    assert out.stations_by_state == [("Kerala", 2), ("(unknown)", 1)]
    assert (out.bills, out.bills_typed, out.bills_image, out.bills_new_30d) == (2, 1, 1, 1)
    assert (out.images, out.images_mb) == (1, 3.0)
    assert (out.forecasts, out.forecasts_new_30d) == (2, 1)
    assert out.forecasts_by_model == [("owner_peer_v0", 2)]
    assert (out.band.checked, out.band.inside, out.band.waiting) == (1, 1, 1)


def test_no_query_reads_a_phone_or_the_image_bytes(db: sessionmaker[Session]) -> None:
    with db() as s:
        seed(s)
        seen: list[str] = []
        event.listen(s.get_bind(), "before_cursor_execute", lambda *a: seen.append(a[2]))
        console_summary.load(s, NOW)
    sql = "\n".join(seen)
    assert "sum(owner_bill_images.size_bytes)" in sql  # the listener saw the queries
    assert "owner_accounts.phone" not in sql
    assert "owner_bill_images.data" not in sql
    assert "owner_stations.name" not in sql
    assert "owner_stations.address" not in sql
    assert "owner_stations.lat" not in sql


# --- the route -------------------------------------------------------------------------


def _client(db: sessionmaker[Session], **settings: object) -> TestClient:
    def session() -> Iterator[Session]:
        s = db()
        try:
            yield s
        finally:
            s.close()

    app = create_app()
    app.dependency_overrides[get_session] = session
    app.dependency_overrides[get_settings] = lambda: Settings(
        env="test", _env_file=None, **settings
    )
    return TestClient(app)


def test_the_panel_needs_the_console_login(db: sessionmaker[Session]) -> None:
    from app.auth import hash_password

    login = {"console_secret_key": "s" * 32, "console_password_hash": hash_password("pw")}
    with _client(db, **login) as c:
        assert c.get("/api/internal/owners/summary").status_code == 401


def test_the_response_holds_no_personal_data(db: sessionmaker[Session]) -> None:
    with db() as s:
        seed(s)
    with _client(db, console_auth_disabled=True) as c:
        r = c.get("/api/internal/owners/summary")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    body = r.text
    for private in (PHONE, "9876543210", NAME, ADDRESS, "9.9817", "76.2755"):
        assert private not in body
    out = r.json()
    assert out["stations"] == 3
    assert out["band"]["expected_inside"] == 0.8
    assert out["stations_by_state"][0] == {"name": "Kerala", "count": 2}
