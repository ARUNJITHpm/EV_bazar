"""The five road rows added 2026-12-06: nearest junction, signal, roundabout, speed limit, lanes.

What is pinned: a search that ran and found nothing reads "none mapped",
never "not assessed"; a failed fetch reads "not assessed", never "none"; an
untagged speed limit is "not mapped" and unverified; and speeds band the way
the thresholds say.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from sqlalchemy.orm import Session

from app.domain.context.roads import RoadFeatures
from app.domain.demand.synthetic import load_weights
from app.domain.report.assemble import _kmh, assemble_report
from tests.test_report_pipeline import COMPETITORS, POIS, PRESENCE, ROADS, SPEC
from tests.test_report_pipeline import session as session  # noqa: F401 - fixture

FULL = replace(
    ROADS,
    nearest_junction_m=120.0,
    nearest_signal_m=280.0,
    nearest_roundabout_m=None,
    maxspeed="60",
    lanes=2,
    searched=True,
)


def _rows(session: Session, roads: RoadFeatures | None) -> dict[str, Any]:
    payload = assemble_report(
        session,
        SPEC,
        load_weights(),
        roads=roads,
        pois=POIS,
        competitors=COMPETITORS,
        presence=PRESENCE,
    ).payload
    return {f.label: f for f in payload.site_facts}


def test_each_reading_prints_in_metres_with_its_direction(session: Session) -> None:  # noqa: F811
    rows = _rows(session, FULL)
    assert (rows["Nearest junction"].value, rows["Nearest junction"].direction) == (
        "120 m",
        "favours",
    )
    assert rows["Nearest traffic signal"].value == "280 m"
    assert rows["Nearest roundabout"].value == "none mapped within 1 km"
    assert not rows["Nearest roundabout"].unverified
    assert rows["Speed limit"].value == "60 km/h"
    assert rows["Speed limit"].direction == "neutral"
    # The fixture road is divided, so OSM's lane count is per carriageway.
    assert rows["Lanes"].value == "2 per direction"


def test_no_junction_on_the_main_road_argues_against(session: Session) -> None:  # noqa: F811
    rows = _rows(session, replace(FULL, nearest_junction_m=None))
    assert rows["Nearest junction"].direction == "against"
    assert rows["Nearest junction"].value.startswith("none on the main road")


def test_a_failed_fetch_is_not_assessed_never_none(session: Session) -> None:  # noqa: F811
    rows = _rows(session, None)
    for label in (
        "Nearest junction",
        "Nearest traffic signal",
        "Nearest roundabout",
        "Speed limit",
        "Lanes",
    ):
        assert rows[label].value == "not assessed", label
        assert rows[label].unverified, label


def test_an_untagged_speed_limit_is_not_mapped(session: Session) -> None:  # noqa: F811
    rows = _rows(session, replace(FULL, maxspeed=None, lanes=None))
    assert rows["Speed limit"].value == "not mapped"
    assert rows["Speed limit"].unverified
    assert rows["Lanes"].value == "not mapped"


def test_speed_tags_are_read_as_kmh() -> None:
    assert _kmh("60") == 60
    assert _kmh("50 km/h") == 50
    assert _kmh("40 mph") is not None and round(_kmh("40 mph") or 0) == 64
    assert _kmh("IN:urban") is None
    assert _kmh(None) is None
