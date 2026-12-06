"""PART 2.1 - the road parse over fixture Overpass bodies. Pure.

The geometry is arranged so the answers are checkable by hand: the site sits
at (8.567, 76.873); one trunk way runs east-west 40 m to its north; a
secondary way crosses it at a shared node ~117 m away.
"""

from __future__ import annotations

from typing import Any

from app.domain.context.roads import RoadFeatures, build_roads_query, parse_roads

LAT, LNG = 8.567, 76.873
#: ~40 m of latitude.
DLAT_40M = 40 / 111_195
#: ~300 m of latitude.
DLAT_300M = 300 / 111_195


def _fixture() -> dict[str, Any]:
    a = {"lat": LAT + DLAT_40M, "lon": LNG - 0.001}
    b = {"lat": LAT + DLAT_40M, "lon": LNG + 0.001}
    c = {"lat": LAT - DLAT_300M, "lon": LNG + 0.001}
    return {
        "elements": [
            {
                "type": "way",
                "id": 1,
                "nodes": [1, 2],
                "geometry": [a, b],
                "tags": {"highway": "trunk", "ref": "NH 66", "oneway": "yes"},
            },
            {
                "type": "way",
                "id": 2,
                "nodes": [2, 3],
                "geometry": [b, c],
                "tags": {"highway": "secondary", "name": "Service Road"},
            },
        ]
    }


def test_nearest_major_road_with_distance_and_class() -> None:
    f = parse_roads(_fixture(), LAT, LNG)
    assert f.nearest_class == "trunk"
    assert f.nearest_ref == "NH 66"
    assert f.distance_m is not None and 35 <= f.distance_m <= 45


def test_carriageway_pair_reads_as_divided() -> None:
    """OSM maps a divided road as paired oneway ways - the flag that says the
    median-access penalty MAY apply (PLAN 2.1)."""
    assert parse_roads(_fixture(), LAT, LNG).divided is True


def test_shared_node_within_radius_counts_as_a_junction() -> None:
    f = parse_roads(_fixture(), LAT, LNG)
    assert f.junction_count_500m == 1


def test_ties_break_toward_the_bigger_road() -> None:
    body = _fixture()
    # Put a secondary at the same distance as the trunk: the trunk must win.
    body["elements"].append(
        {
            "type": "way",
            "id": 3,
            "nodes": [4, 5],
            "geometry": [
                {"lat": LAT + DLAT_40M, "lon": LNG - 0.002},
                {"lat": LAT + DLAT_40M, "lon": LNG + 0.002},
            ],
            "tags": {"highway": "secondary"},
        }
    )
    assert parse_roads(body, LAT, LNG).nearest_class == "trunk"


def test_empty_body_yields_all_none_never_a_guess() -> None:
    f = parse_roads({"elements": []}, LAT, LNG)
    # The search ran and found nothing: searched, but every reading None.
    assert f == RoadFeatures(None, None, None, None, junction_count_500m=0, searched=True)


def test_malformed_body_yields_none_features() -> None:
    """Real responses will be missing data (AGENTS.md null-handling rule)."""
    assert parse_roads(None, LAT, LNG).nearest_class is None
    assert parse_roads({"remark": "timeout"}, LAT, LNG).distance_m is None
    assert parse_roads({"elements": [{"type": "way"}]}, LAT, LNG).nearest_class is None


def test_query_names_the_major_classes_and_the_point() -> None:
    q = build_roads_query(LAT, LNG)
    assert "trunk" in q and "primary" in q
    assert f"{LAT}" in q and f"{LNG}" in q
    assert "out body geom" in q


# --- added 2026-12-06: nearest junction, signal, roundabout, speed, lanes -----

#: ~150 m and ~600 m of latitude.
DLAT_150M = 150 / 111_195
DLAT_600M = 600 / 111_195


def _with_side_road_signal_and_roundabout() -> dict[str, Any]:
    body = _fixture()
    trunk = body["elements"][0]
    trunk["tags"].update({"maxspeed": "60", "lanes": "2"})
    # A residential lane meets the trunk at a NEW node 1 (the trunk's west end,
    # ~150 m from the site) - closer than the trunk/secondary junction.
    west = trunk["geometry"][0]
    body["elements"].append(
        {
            "type": "way",
            "id": 10,
            "nodes": [1, 11],
            "geometry": [west, {"lat": LAT + DLAT_150M, "lon": LNG - 0.001}],
            "tags": {"highway": "residential"},
        }
    )
    # Two residential lanes meeting each other, NOT on a main road: never a
    # "junction on the main road", however close.
    body["elements"].append(
        {
            "type": "way",
            "id": 12,
            "nodes": [20, 21],
            "geometry": [{"lat": LAT, "lon": LNG}, {"lat": LAT - DLAT_40M, "lon": LNG}],
            "tags": {"highway": "residential"},
        }
    )
    body["elements"].append(
        {
            "type": "way",
            "id": 13,
            "nodes": [20, 22],
            "geometry": [{"lat": LAT, "lon": LNG}, {"lat": LAT, "lon": LNG + 0.0005}],
            "tags": {"highway": "residential"},
        }
    )
    body["elements"].append(
        {
            "type": "node",
            "id": 30,
            "lat": LAT - DLAT_300M,
            "lon": LNG,
            "tags": {"highway": "traffic_signals"},
        }
    )
    body["elements"].append(
        {
            "type": "way",
            "id": 31,
            "nodes": [40, 41],
            "geometry": [
                {"lat": LAT - DLAT_600M, "lon": LNG},
                {"lat": LAT - DLAT_600M, "lon": LNG + 0.0005},
            ],
            "tags": {"highway": "tertiary", "junction": "roundabout"},
        }
    )
    return body


def test_the_nearest_junction_is_where_a_side_road_meets_the_main_road() -> None:
    f = parse_roads(_with_side_road_signal_and_roundabout(), LAT, LNG)
    # Node 1: ~40 m north, ~110 m west of the site.
    assert f.nearest_junction_m is not None and 110 <= f.nearest_junction_m <= 125
    # The 500 m count still counts main-road-with-main-road junctions only.
    assert f.junction_count_500m == 1


def test_a_minor_road_is_never_the_nearest_main_road() -> None:
    f = parse_roads(_with_side_road_signal_and_roundabout(), LAT, LNG)
    assert f.nearest_class == "trunk"


def test_signal_roundabout_speed_and_lanes_are_read() -> None:
    f = parse_roads(_with_side_road_signal_and_roundabout(), LAT, LNG)
    assert f.nearest_signal_m is not None and 295 <= f.nearest_signal_m <= 305
    assert f.nearest_roundabout_m is not None and 595 <= f.nearest_roundabout_m <= 605
    assert f.maxspeed == "60"
    assert f.lanes == 2
    assert f.searched


def test_nothing_nearby_is_none_and_untagged_is_none() -> None:
    f = parse_roads(_fixture(), LAT, LNG)
    assert f.nearest_signal_m is None
    assert f.nearest_roundabout_m is None
    assert f.maxspeed is None and f.lanes is None
    assert f.searched


def test_messy_lane_tags_are_dropped_not_guessed() -> None:
    body = _fixture()
    body["elements"][0]["tags"]["lanes"] = "2;3"
    assert parse_roads(body, LAT, LNG).lanes is None


def test_query_also_asks_for_side_roads_signals_and_roundabouts() -> None:
    q = build_roads_query(LAT, LNG)
    assert "residential" in q and "trunk_link" in q
    assert '"highway"="traffic_signals"' in q
    assert '"junction"="roundabout"' in q
