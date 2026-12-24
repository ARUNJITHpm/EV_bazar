"""The measured-usage demand model - ``usage_v1``. PURE.

Same contract as ``synthetic_v0``: one output, ``kwh_per_connector_day``, as a
P10/P50/P90 band with a ramp. The difference is where the band comes from: it
is read off what running chargers of the same size actually sold, not a
formula over signals.

Three limits travel with every prediction, because the report prints them:

* **It means "if the charger is kept running".** Chargers that sold nothing
  for most of the window were removed before fitting, not filled in with
  invented sales. ``UsageClass.removed`` says how many.
* **One charger box.** The measured sites are almost all single-box sites, so
  asking for two boxes is refused rather than doubled.
* **Measured in named states only.** ``covers`` says whether a state is one of
  them; elsewhere the caller must label the band as not tested there.

The fitted numbers are private: they live in ``demand_models`` (see
``store.py``), never in this repository.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.domain.demand.synthetic import SyntheticPrediction

MODEL_VERSION = "usage_v1"
DAYS_PER_YEAR = 365.0


class UnsupportedChargerError(ValueError):
    """No measured band exists for this charger. Breakeven still does."""


@dataclass(frozen=True)
class UsageClass:
    """kWh a day per charger BOX, for one charger size."""

    box_kw: float
    p10: float
    p50: float
    p90: float
    #: Running chargers the band was read from.
    chargers: int
    #: Chargers of this size left out because they had mostly stopped selling.
    removed: int


@dataclass(frozen=True)
class UsageModel:
    model_version: str
    #: First and last month of the measured year, "YYYY-MM".
    window: tuple[str, str]
    classes: tuple[UsageClass, ...]
    #: Share of steady sales per opening year; the last value repeats.
    ramp: tuple[float, ...]
    #: LGD state codes the chargers stand in.
    states: tuple[int, ...]
    #: Share of real results that fell inside the band in areas held out of
    #: the fit.
    inside_share: float
    #: Operators whose records are in the fit. Private; the report names one
    #: only when it also appears in the operator comparison.
    suppliers: tuple[str, ...]

    def covers(self, lgd_state_code: int) -> bool:
        return lgd_state_code in self.states

    def for_box(self, box_kw: float) -> UsageClass:
        for c in self.classes:
            if abs(c.box_kw - box_kw) < 0.5:
                return c
        sizes = ", ".join(f"{c.box_kw:g}" for c in self.classes)
        raise UnsupportedChargerError(
            f"no measured usage for a {box_kw:g} kW charger (measured sizes: {sizes} kW)"
        )


def model_from_params(params: dict[str, Any]) -> UsageModel:
    """The stored JSON, typed and checked. A malformed row must fail here, not
    print a nonsense band in a customer's report."""
    classes = tuple(
        UsageClass(
            box_kw=float(c["box_kw"]),
            p10=float(c["p10"]),
            p50=float(c["p50"]),
            p90=float(c["p90"]),
            chargers=int(c["chargers"]),
            removed=int(c["removed"]),
        )
        for c in params["classes"]
    )
    ramp = tuple(float(r) for r in params["ramp"])
    if not classes or any(not 0 <= c.p10 <= c.p50 <= c.p90 <= c.box_kw * 24 for c in classes):
        raise ValueError("demand model row has a band that is empty, unordered or impossible")
    if not ramp or any(not 0 < r <= 1 for r in ramp):
        raise ValueError("demand model row has an invalid ramp")
    start, end = params["window"]
    return UsageModel(
        model_version=str(params["model_version"]),
        window=(str(start), str(end)),
        classes=classes,
        ramp=ramp,
        states=tuple(int(s) for s in params["states"]),
        inside_share=float(params["holdout"]["inside_share"]),
        suppliers=tuple(str(s) for s in params["suppliers"]),
    )


def predict_usage(
    model: UsageModel, *, box_kw: float, guns: int, boxes: int = 1
) -> SyntheticPrediction:
    """The band for one charger box, shared equally across its guns.

    The rest of the pipeline counts connectors, so the box's sales are divided
    by its guns here and multiplied back by the connector count there. Rated
    power is split the same way, which leaves utilisation unchanged.
    """
    if boxes != 1:
        raise UnsupportedChargerError(
            "measured usage describes single-charger sites; got more than one"
        )
    if guns < 1:
        raise ValueError("guns must be at least 1")
    c = model.for_box(box_kw)
    p10, p50, p90 = (v / guns for v in (c.p10, c.p50, c.p90))

    def ramp(per_day: float) -> tuple[float, ...]:
        return tuple(round(per_day * DAYS_PER_YEAR * r, 1) for r in model.ramp)

    return SyntheticPrediction(
        model_version=model.model_version,
        kwh_per_connector_day_p10=round(p10, 2),
        kwh_per_connector_day_p50=round(p50, 2),
        kwh_per_connector_day_p90=round(p90, 2),
        kwh_year_ramp_p10=ramp(p10),
        kwh_year_ramp_p50=ramp(p50),
        kwh_year_ramp_p90=ramp(p90),
        unknown_inputs=0,
    )
