"""usage_v1: the measured-usage model, its fit and its release gate.

Every number here is invented. The fitted ones are private and live in the
database, so nothing in this file may be copied from them.
"""

from __future__ import annotations

import random

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.domain.demand.store import latest_usage_model, save_usage_model
from app.domain.demand.usage import (
    UnsupportedChargerError,
    UsageModel,
    model_from_params,
    predict_usage,
)
from app.domain.demand.usage_fit import (
    DAYS_PER_MONTH,
    ChargerYear,
    first_year_share,
    fit,
    gate,
    size_class,
)
from app.models.demand_model import DemandModel

PARAMS = {
    "model_version": "usage_v1",
    "window": ["2025-01", "2025-12"],
    "states": [32],
    "classes": [
        {"box_kw": 30.0, "p10": 10.0, "p50": 20.0, "p90": 40.0, "chargers": 50, "removed": 5},
        {"box_kw": 60.0, "p10": 40.0, "p50": 90.0, "p90": 200.0, "chargers": 60, "removed": 12},
    ],
    "ramp": [0.5, 1.0],
    "holdout": {"error": 5.0, "plain_error": 9.0, "inside_share": 0.8},
    "suppliers": ["Acme Charge"],
}


@pytest.fixture
def model() -> UsageModel:
    return model_from_params(PARAMS)


def test_a_box_is_shared_across_its_guns(model: UsageModel) -> None:
    one = predict_usage(model, box_kw=60, guns=1)
    two = predict_usage(model, box_kw=60, guns=2)
    assert one.kwh_per_connector_day_p50 == 90
    # Two guns do not double what the box sells.
    assert two.kwh_per_connector_day_p50 * 2 == one.kwh_per_connector_day_p50
    assert two.kwh_year_ramp_p50[0] * 2 == pytest.approx(90 * 365 * 0.5)
    assert one.model_version == "usage_v1"


def test_the_first_year_is_smaller(model: UsageModel) -> None:
    ramp = predict_usage(model, box_kw=30, guns=1).kwh_year_ramp_p50
    assert ramp == (3650.0, 7300.0)


def test_sizes_we_never_measured_are_refused(model: UsageModel) -> None:
    with pytest.raises(UnsupportedChargerError, match="120 kW"):
        predict_usage(model, box_kw=120, guns=2)


def test_more_than_one_charger_is_refused(model: UsageModel) -> None:
    with pytest.raises(UnsupportedChargerError):
        predict_usage(model, box_kw=60, guns=2, boxes=2)


def test_coverage_is_by_state(model: UsageModel) -> None:
    assert model.covers(32)
    assert not model.covers(33)


@pytest.mark.parametrize(
    "broken",
    [
        {"classes": []},
        {"classes": [{**PARAMS["classes"][0], "p10": 30.0}]},  # type: ignore[index, dict-item]
        {"classes": [{**PARAMS["classes"][0], "p90": 9999.0}]},  # type: ignore[index, dict-item]
        {"ramp": [0.0]},
        {"ramp": []},
    ],
)
def test_a_bad_stored_row_fails_loudly(broken: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        model_from_params({**PARAMS, **broken})


# --- the fit ---------------------------------------------------------------------


def _charger(
    kw: float, per_day: float, *, area: int, active: int = 12, age: int = 5
) -> ChargerYear:
    return ChargerYear(
        max_kw=kw,
        lat=9.0 + area * 0.5,
        lng=76.5,
        age_months=age,
        active_months=active,
        kwh=per_day * active * DAYS_PER_MONTH,
    )


def _town(n: int = 60) -> list[ChargerYear]:
    rng = random.Random(1)
    return [
        _charger(kw, rng.uniform(lo, hi), area=i % 7)
        for kw, lo, hi in ((30.0, 10, 50), (60.0, 80, 200))
        for i in range(n)
    ]


def test_stopped_chargers_are_removed_not_counted_as_zero() -> None:
    running = _town()
    stopped = [_charger(60.0, 100, area=i % 7, active=5) for i in range(9)]
    with_stopped = fit([*running, *stopped], window=("2025-01", "2025-12"), states=(32,))
    without = fit(running, window=("2025-01", "2025-12"), states=(32,))
    assert with_stopped["classes"][1]["removed"] == 9
    assert with_stopped["classes"][1]["p50"] == without["classes"][1]["p50"]


def test_a_charger_with_gaps_is_measured_over_the_months_it_ran() -> None:
    assert _charger(30.0, 40, area=0, active=6).per_day == pytest.approx(40)
    assert _charger(30.0, 40, area=0, active=0).per_day == 0


def test_a_good_fit_passes_and_loads() -> None:
    params = fit(_town(), window=("2025-01", "2025-12"), states=(32,))
    assert params["holdout"]["error"] < params["holdout"]["plain_error"]
    assert gate(params) == []
    model = model_from_params({**params, "suppliers": ["Acme Charge"]})
    assert model.for_box(60).chargers == 60


def test_a_fit_without_its_supplier_does_not_load() -> None:
    """Otherwise a report could recommend the supplier and never disclose it."""
    with pytest.raises(KeyError, match="suppliers"):
        model_from_params(fit(_town(), window=("2025-01", "2025-12"), states=(32,)))


def test_the_gate_names_each_failure() -> None:
    bad = {"holdout": {"error": 9.0, "plain_error": 9.0, "inside_share": 0.6}}
    problems = gate(bad)
    assert len(problems) == 2
    assert "does not beat" in problems[0]
    assert "60%" in problems[1]


def test_too_few_chargers_gives_no_band() -> None:
    with pytest.raises(ValueError, match="running 30 kW"):
        fit(_town(10), window=("2025-01", "2025-12"), states=(32,))


def test_new_chargers_shape_the_first_year_and_few_of_them_do_not() -> None:
    old = [_charger(60.0, 100, area=0) for _ in range(5)]
    young = [
        ChargerYear(
            60.0,
            9.0,
            76.5,
            -3,
            2,
            100 * DAYS_PER_MONTH,
            ((0, 40 * DAYS_PER_MONTH), (1, 60 * DAYS_PER_MONTH)),
        )
        for _ in range(25)
    ]
    assert first_year_share([*old, *young]) == (0.5, 25)
    assert first_year_share([*old, *young[:10]]) == (1.0, 10)


def test_size_classes_leave_gaps_unfilled() -> None:
    assert size_class(30) == 30
    assert size_class(60) == 60
    assert size_class(45) is None
    assert size_class(120) is None


def test_the_newest_fit_is_the_one_read() -> None:
    engine = create_engine("sqlite://")
    DemandModel.__table__.create(engine)
    with Session(engine) as s:
        assert latest_usage_model(s) is None
        save_usage_model(s, PARAMS, source_sha256="a" * 64)
        save_usage_model(s, {**PARAMS, "ramp": [0.7, 1.0]}, source_sha256="b" * 64)
        stored = latest_usage_model(s)
        assert stored is not None and stored.ramp == (0.7, 1.0)
