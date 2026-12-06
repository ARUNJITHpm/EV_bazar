"""Google Maps for two report factors: nearest town or city, EV stations within 10 km.

Owner's call, 2026-12-06. What is pinned here is mostly about money:

* a location is paid for ONCE - the second ask is served from
  ``google_place_cache`` with no call made;
* every paid call leaves an ``api_usage_events`` row (AGENTS.md 10);
* at the monthly cap the call is refused, nothing is stored, and the report
  still builds;
* a refused key (HTTP 200 + REQUEST_DENIED) is never stored as "no city";
* Google's 20-result ceiling is printed as "20 or more", never as 20.

No real calls: Google is replaced by an ``httpx.MockTransport``.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import httpx
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.config import PaidProvider
from app.domain.context.google_places import (
    EvStations10km,
    GooglePlaceFacts,
    NearestCity,
    distance_m,
    google_place_facts,
    parse_locality,
)
from app.domain.demand.synthetic import load_weights
from app.domain.report.assemble import assemble_report
from app.metering.cards import seed_price_cards
from app.models import Base
from app.models.api_usage import ApiUsageEvent, UsageStatus
from app.models.google_places import GooglePlaceCache
from app.models.price_cards import ProviderPriceCard
from tests.test_report_pipeline import COMPETITORS, POIS, PRESENCE, ROADS, SPEC
from tests.test_report_pipeline import session as report_session  # noqa: F401 - fixture

KEYED = PaidProvider(api_key="k", monthly_cap=1000, console_cap_confirmed=True)
LAT, LNG = 8.567, 76.873

LOCALITY = {
    "status": "OK",
    "results": [
        {
            "types": ["locality", "political"],
            "address_components": [
                {"long_name": "Thiruvananthapuram", "types": ["locality", "political"]},
                {"long_name": "Kerala", "types": ["administrative_area_level_1"]},
            ],
            "geometry": {"location": {"lat": 8.5241, "lng": 76.9366}},
        }
    ],
}


def _places(n: int) -> dict[str, Any]:
    return {"places": [{"id": f"p{i}"} for i in range(n)]}


class FakeGoogle:
    def __init__(self, *, locality: dict[str, Any] = LOCALITY, ev: int = 7) -> None:
        self.locality = locality
        self.ev = ev
        self.calls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if "geocode" in request.url.path:
            self.calls.append("geocode")
            return httpx.Response(200, json=self.locality)
        self.calls.append("nearby")
        body = json.loads(request.content)
        assert body["includedTypes"] == ["electric_vehicle_charging_station"]
        assert body["locationRestriction"]["circle"]["radius"] == 10_000.0
        assert request.headers["X-Goog-FieldMask"] == "places.id,places.displayName,places.location"
        return httpx.Response(200, json=_places(self.ev))


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(
        engine,
        tables=[
            ApiUsageEvent.__table__,  # type: ignore[list-item]
            GooglePlaceCache.__table__,  # type: ignore[list-item]
            ProviderPriceCard.__table__,  # type: ignore[list-item]
        ],
    )
    with Session(engine) as s:
        seed_price_cards(s)
        yield s


def _facts(session: Session, fake: FakeGoogle, config: PaidProvider = KEYED) -> GooglePlaceFacts:
    with httpx.Client(transport=httpx.MockTransport(fake)) as client:
        facts = google_place_facts(session, client, config, LAT, LNG)
    assert facts is not None
    return facts


def _usage(session: Session) -> list[ApiUsageEvent]:
    return list(session.execute(select(ApiUsageEvent)).scalars())


# --- pure parts ---------------------------------------------------------------


def test_the_locality_is_read_with_its_centre() -> None:
    assert parse_locality(LOCALITY) == ("Thiruvananthapuram", 8.5241, 76.9366)
    assert parse_locality({"status": "ZERO_RESULTS", "results": []}) is None


def test_distance_is_great_circle_metres() -> None:
    # One degree of latitude is ~111.2 km anywhere.
    assert distance_m(8.0, 76.0, 9.0, 76.0) == pytest.approx(111_195, rel=1e-3)


# --- money --------------------------------------------------------------------


def test_both_factors_cost_one_call_each_and_are_metered(session: Session) -> None:
    fake = FakeGoogle()
    facts = _facts(session, fake)

    assert fake.calls == ["geocode", "nearby"]
    assert facts.nearest_city is not None
    assert facts.nearest_city.name == "Thiruvananthapuram"
    assert facts.nearest_city.distance_m == pytest.approx(distance_m(LAT, LNG, 8.5241, 76.9366))
    assert facts.ev_10km is not None and facts.ev_10km.count == 7
    rows = _usage(session)
    assert sorted(r.operation for r in rows) == ["geocode", "places_nearby"]
    assert all(r.status == UsageStatus.OK for r in rows)


def test_the_same_location_is_never_paid_for_twice(session: Session) -> None:
    fake = FakeGoogle()
    _facts(session, fake)
    again = _facts(session, fake)

    assert fake.calls == ["geocode", "nearby"], "the second ask must come from the stored answer"
    assert len(_usage(session)) == 2
    assert again.ev_10km is not None and again.ev_10km.count == 7


def test_nothing_found_is_stored_too(session: Session) -> None:
    fake = FakeGoogle(locality={"status": "ZERO_RESULTS", "results": []})
    first = _facts(session, fake)
    _facts(session, fake)
    assert first.nearest_city is None
    assert fake.calls.count("geocode") == 1


def test_a_refused_key_is_not_stored_as_no_city(session: Session) -> None:
    fake = FakeGoogle(locality={"status": "REQUEST_DENIED", "error_message": "bad key"})
    facts = _facts(session, fake)
    assert facts.nearest_city is None
    assert session.get(GooglePlaceCache, f"locality:{LAT:.5f},{LNG:.5f}") is None
    assert any(r.status == UsageStatus.ERROR for r in _usage(session))


def test_at_the_cap_no_call_is_made_and_nothing_is_stored(session: Session) -> None:
    fake = FakeGoogle()
    capped = PaidProvider(api_key="k", monthly_cap=1, console_cap_confirmed=True)
    session.add(
        ApiUsageEvent(
            provider="google_maps",
            operation="geocode",
            status=UsageStatus.OK,
            units_in=1,
            cost_paise=0,
            price_card_version="test",
            billing_month=dt.datetime.now(dt.UTC).date().replace(day=1),
        )
    )
    session.flush()
    facts = _facts(session, fake, capped)
    assert fake.calls == []
    assert facts == GooglePlaceFacts(nearest_city=None, ev_10km=None)
    assert session.execute(select(GooglePlaceCache)).first() is None


def test_no_key_means_no_lookup(session: Session) -> None:
    with httpx.Client(transport=httpx.MockTransport(FakeGoogle())) as client:
        assert google_place_facts(session, client, PaidProvider(), LAT, LNG) is None


def test_googles_ceiling_of_twenty_is_flagged(session: Session) -> None:
    facts = _facts(session, FakeGoogle(ev=20))
    assert facts.ev_10km is not None and facts.ev_10km.at_limit


# --- the report ---------------------------------------------------------------

ON = dt.date(2026, 12, 6)


def _fact(payload: Any, label: str) -> tuple[str, str, bool, str | None]:
    f = next(f for f in payload.site_facts if f.label == label)
    return f.value, f.source, f.unverified, f.direction


def _report(session: Session, google: GooglePlaceFacts | None) -> Any:
    return assemble_report(
        session,
        replace(SPEC),
        load_weights(),
        roads=ROADS,
        pois=POIS,
        competitors=COMPETITORS,
        presence=PRESENCE,
        google=google,
    ).payload


def test_the_report_prints_the_city_by_name_and_the_10km_count(
    report_session: Session,  # noqa: F811
) -> None:
    payload = _report(
        report_session,
        GooglePlaceFacts(
            nearest_city=NearestCity("Thiruvananthapuram", 8_200.0, ON),
            ev_10km=EvStations10km(count=6, at_limit=False, fetched_on=ON),
        ),
    )
    assert _fact(payload, "Distance to nearest city") == (
        "8.2 km to the centre of Thiruvananthapuram",
        "Google Maps · 2026-12-06",
        False,
        "favours",
    )
    assert _fact(payload, "Stations within 10 km") == (
        "6",
        "Google Places · 2026-12-06",
        False,
        "neutral",
    )


def test_twenty_is_printed_as_twenty_or_more(report_session: Session) -> None:  # noqa: F811
    payload = _report(
        report_session,
        GooglePlaceFacts(None, EvStations10km(count=20, at_limit=True, fetched_on=ON)),
    )
    value, _, _, direction = _fact(payload, "Stations within 10 km")
    assert value.startswith("20 or more")
    assert direction == "against"


def test_without_google_both_rows_say_not_assessed(report_session: Session) -> None:  # noqa: F811
    payload = _report(report_session, None)
    for label in ("Distance to nearest city", "Stations within 10 km"):
        value, _, unverified, _ = _fact(payload, label)
        assert value == "not assessed"
        assert unverified
