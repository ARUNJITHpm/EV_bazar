"""Two report factors from Google Maps: the nearest town or city, and EV stations within 10 km.

Owner's call, 2026-12-06. Both fill gaps OpenStreetMap and our own inventory
leave open in the report:

* **Distance to nearest city** - Google's reverse geocode, asked only for a
  ``locality`` (Google's word for a town or city), gives the place the site
  belongs to and that place's centre. The distance is measured to the centre
  and the report prints the name, so a reader sees exactly what Google
  matched. In rural India Google's locality can be a large village; printing
  the name is what keeps that visible instead of hidden.
* **Stations within 10 km** - Places API (New) Nearby Search for
  ``electric_vehicle_charging_station`` in a 10 km circle. Google returns at
  most 20 places per query, so 20 is printed as "20 or more", never as 20.

Money rules (AGENTS.md 7 and 10): every call goes through ``meter()``, which
refuses at the monthly cap and writes an ``api_usage_events`` row before the
answer is used. Every answer - including "nothing found" - is stored for good
in ``google_place_cache`` and read back first, so a location is paid for once.
Errors are not stored, so a failed call can be retried.

Nothing here raises to the report. A missing key, a refusal at cap or a
network error each give ``None`` for that factor, and the report prints it as
"not assessed" with the reason.
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.config import PaidProvider
from app.metering import meter
from app.metering.cards import card_for
from app.metering.counter import QuotaExceededError
from app.models.api_usage import UsageStatus
from app.models.google_places import GooglePlaceCache

PROVIDER = "google_maps"
GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
NEARBY_URL = "https://places.googleapis.com/v1/places:searchNearby"
EV_TYPE = "electric_vehicle_charging_station"
EV_RADIUS_M = 10_000.0
#: Google's own ceiling on one Nearby Search answer.
NEARBY_MAX = 20

KIND_LOCALITY = "locality"
KIND_EV = "ev_stations_10km"


@dataclass(frozen=True)
class NearestCity:
    name: str
    distance_m: float
    fetched_on: dt.date


@dataclass(frozen=True)
class EvStations10km:
    count: int
    #: True when Google returned its maximum, so the real number may be higher.
    at_limit: bool
    fetched_on: dt.date


@dataclass(frozen=True)
class GooglePlaceFacts:
    nearest_city: NearestCity | None
    ev_10km: EvStations10km | None


# --- pure parts ---------------------------------------------------------------


def cache_key(kind: str, lat: float, lng: float) -> str:
    return f"{kind}:{lat:.5f},{lng:.5f}"


def distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in metres (haversine, mean Earth radius)."""
    r = 6_371_008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def parse_locality(payload: dict[str, Any]) -> tuple[str, float, float] | None:
    """The first locality in a reverse-geocode answer: (name, lat, lng)."""
    for result in payload.get("results") or []:
        if not isinstance(result, dict) or "locality" not in (result.get("types") or []):
            continue
        name = next(
            (
                c.get("long_name")
                for c in result.get("address_components") or []
                if isinstance(c, dict) and "locality" in (c.get("types") or [])
            ),
            None,
        )
        loc = (result.get("geometry") or {}).get("location") or {}
        lat, lng = loc.get("lat"), loc.get("lng")
        if name and isinstance(lat, int | float) and isinstance(lng, int | float):
            return str(name), float(lat), float(lng)
    return None


def parse_ev_count(payload: dict[str, Any]) -> int:
    places = payload.get("places")
    return len(places) if isinstance(places, list) else 0


def nearest_city_from(
    payload: dict[str, Any], lat: float, lng: float, fetched_on: dt.date
) -> NearestCity | None:
    found = parse_locality(payload)
    if found is None:
        return None
    name, clat, clng = found
    return NearestCity(name, distance_m(lat, lng, clat, clng), fetched_on)


def ev_from(payload: dict[str, Any], fetched_on: dt.date) -> EvStations10km:
    n = parse_ev_count(payload)
    return EvStations10km(count=n, at_limit=n >= NEARBY_MAX, fetched_on=fetched_on)


# --- the calls ----------------------------------------------------------------


def _cached(session: Session, key: str) -> GooglePlaceCache | None:
    return session.get(GooglePlaceCache, key)


def _store(session: Session, key: str, kind: str, payload: dict[str, Any]) -> GooglePlaceCache:
    row = GooglePlaceCache(
        cache_key=key, kind=kind, fetched_at=dt.datetime.now(dt.UTC), raw_response=payload
    )
    session.add(row)
    session.flush()
    return row


def _fetch_locality(client: httpx.Client, api_key: str, lat: float, lng: float) -> dict[str, Any]:
    response = client.get(
        GEOCODE_URL,
        params={"latlng": f"{lat},{lng}", "result_type": "locality", "key": api_key},
        timeout=10.0,
    )
    response.raise_for_status()
    payload: dict[str, Any] = response.json()
    status = payload.get("status")
    if status not in ("OK", "ZERO_RESULTS"):
        # REQUEST_DENIED / OVER_QUERY_LIMIT arrive as HTTP 200. Raising makes
        # the meter record an error and keeps the bad answer out of the cache.
        raise RuntimeError(f"Google geocode status {status}: {payload.get('error_message', '')}")
    return payload


def _fetch_ev(client: httpx.Client, api_key: str, lat: float, lng: float) -> dict[str, Any]:
    response = client.post(
        NEARBY_URL,
        headers={
            "X-Goog-Api-Key": api_key,
            # Only what a count needs: keeps the call on the cheapest SKU.
            "X-Goog-FieldMask": "places.id,places.displayName,places.location",
        },
        json={
            "includedTypes": [EV_TYPE],
            "maxResultCount": NEARBY_MAX,
            "rankPreference": "DISTANCE",
            "locationRestriction": {
                "circle": {"center": {"latitude": lat, "longitude": lng}, "radius": EV_RADIUS_M}
            },
        },
        timeout=10.0,
    )
    response.raise_for_status()
    payload: dict[str, Any] = response.json()
    return payload


def _lookup(
    session: Session,
    client: httpx.Client,
    config: PaidProvider,
    *,
    kind: str,
    operation: str,
    lat: float,
    lng: float,
) -> GooglePlaceCache | None:
    key = cache_key(kind, lat, lng)
    row = _cached(session, key)
    if row is not None:
        return row
    assert config.api_key is not None
    fetch = _fetch_locality if kind == KIND_LOCALITY else _fetch_ev
    try:
        with meter(
            session,
            provider=PROVIDER,
            operation=operation,
            config=config,
            card=card_for(session, PROVIDER, operation),
            caused_by=f"report_{kind}",
        ) as m:
            payload = fetch(client, config.api_key, lat, lng)
            m.record(units_in=1, status=UsageStatus.OK)
    except (QuotaExceededError, httpx.HTTPError, RuntimeError, ValueError):
        return None
    return _store(session, key, kind, payload)


def google_place_facts(
    session: Session, client: httpx.Client, config: PaidProvider, lat: float, lng: float
) -> GooglePlaceFacts | None:
    """Both factors for one site, from the stored answers or one paid call each.

    ``None`` when no Google key is configured - the report then says "not
    assessed" exactly as it did before. The caller commits the session; the
    usage rows and stored answers must be committed even on a dry run,
    because the money has been spent either way.
    """
    if not config.enabled:
        return None
    city_row = _lookup(
        session, client, config, kind=KIND_LOCALITY, operation="geocode", lat=lat, lng=lng
    )
    ev_row = _lookup(
        session, client, config, kind=KIND_EV, operation="places_nearby", lat=lat, lng=lng
    )
    city = (
        None
        if city_row is None or city_row.raw_response is None
        else nearest_city_from(city_row.raw_response, lat, lng, city_row.fetched_at.date())
    )
    ev = (
        None
        if ev_row is None or ev_row.raw_response is None
        else ev_from(ev_row.raw_response, ev_row.fetched_at.date())
    )
    return GooglePlaceFacts(nearest_city=city, ev_10km=ev)
