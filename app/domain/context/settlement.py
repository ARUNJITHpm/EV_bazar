"""The nearest town or city, from OpenStreetMap place nodes.

Same split as ``roads`` and ``poi``: the query and the parse are pure, and
only ``fetch_nearest_town`` touches the network. A place node is a point put
down by a mapper near the centre, so the distance is to the centre, not to
the edge of town.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from app.domain.context.overpass import OverpassClient

TOWN_RADIUS_M = 40_000
_EARTH_RADIUS_M = 6_371_000.0


@dataclass(frozen=True)
class NearestTown:
    name: str
    distance_m: float


def build_town_query(lat: float, lng: float, *, radius_m: int = TOWN_RADIUS_M) -> str:
    return (
        "[out:json][timeout:45];\n"
        f'node(around:{radius_m},{lat},{lng})["place"~"^(city|town)$"];\n'
        "out body;"
    )


def _distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    a = (
        math.sin(math.radians(lat2 - lat1) / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(math.radians(lng2 - lng1) / 2) ** 2
    )
    return 2 * _EARTH_RADIUS_M * math.asin(math.sqrt(a))


def parse_nearest_town(payload: Any, lat: float, lng: float) -> NearestTown | None:
    """None when nothing named was mapped within the radius, or the body is junk."""
    elements = payload.get("elements") if isinstance(payload, dict) else None
    best: NearestTown | None = None
    for el in elements if isinstance(elements, list) else []:
        if not isinstance(el, dict) or "lat" not in el or "lon" not in el:
            continue
        tags = el.get("tags")
        name = (tags.get("name:en") or tags.get("name")) if isinstance(tags, dict) else None
        if not name:
            continue
        d = _distance_m(lat, lng, float(el["lat"]), float(el["lon"]))
        if best is None or d < best.distance_m:
            best = NearestTown(str(name), round(d))
    return best


def fetch_nearest_town(client: OverpassClient, lat: float, lng: float) -> NearestTown | None:
    return parse_nearest_town(client.query(build_town_query(lat, lng)), lat, lng)
