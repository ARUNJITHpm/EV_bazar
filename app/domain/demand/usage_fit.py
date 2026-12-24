"""Fitting and gating ``usage_v1``. PURE: rows in, params out.

The method, and why it is this plain:

* Take chargers that had already opened before the measured year began, and
  that sold something in at least ``MIN_ACTIVE_MONTHS`` of its 12 months.
  Chargers below that are removed. Keeping them as zeros, or filling them
  with an average or a median, was tested and predicted running chargers
  worse; a filled value would also be an invented sale.
* The band is the 10th, 50th and 90th percentile of kWh a day, per size.
* It is tested on areas it has not seen (about 55 km squares), so a charger's
  own neighbours never vouch for it.

``gate`` decides whether a fit may be released. It is code, not a judgement
made after looking at the numbers.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt

from app.domain.demand.usage import MODEL_VERSION

WINDOW_MONTHS = 12
MIN_ACTIVE_MONTHS = 6
#: The holdout is scored on chargers that ran nearly all year, because that is
#: what the forecast claims to describe.
SCORED_MIN_MONTHS = 10
DAYS_PER_MONTH = 365.0 / 12.0
QUANTILES = (0.1, 0.5, 0.9)
FOLDS = 5
REPEATS = 40
#: A size with fewer running chargers than this gets no band.
MIN_CLASS_CHARGERS = 30
#: Below this many young chargers the ramp is not estimated.
MIN_RAMP_CHARGERS = 20
INSIDE_RANGE = (0.75, 0.85)
#: Box sizes sold, and the nameplate range that counts as each.
SIZE_CLASSES: dict[float, tuple[float, float]] = {30.0: (26.0, 35.0), 60.0: (55.0, 65.0)}

Array = npt.NDArray[np.float64]


@dataclass(frozen=True)
class ChargerYear:
    """One charger's measured year."""

    max_kw: float
    lat: float
    lng: float
    #: Whole months between its first sale and the start of the window.
    #: Zero or more means it was open for the whole window; negative means it
    #: opened during it.
    age_months: int
    active_months: int
    kwh: float
    #: kWh by month of life, first 12 months only, for the ramp. Months the
    #: charger did not sell are absent.
    first_year_kwh: tuple[tuple[int, float], ...] = ()

    @property
    def per_day(self) -> float:
        """kWh a day over the months it ran."""
        return self.kwh / (self.active_months * DAYS_PER_MONTH) if self.active_months else 0.0


def size_class(max_kw: float) -> float | None:
    return next((k for k, (lo, hi) in SIZE_CLASSES.items() if lo <= max_kw <= hi), None)


def _area(c: ChargerYear) -> str:
    return f"{round(c.lat * 2)}_{round(c.lng * 2)}"


def _pinball(actual: Array, band: Array) -> float:
    losses = [
        np.mean(np.maximum(q * (actual - band[:, i]), (q - 1) * (actual - band[:, i])))
        for i, q in enumerate(QUANTILES)
    ]
    return float(np.mean(losses))


def holdout(rows: Sequence[ChargerYear], *, repeats: int = REPEATS) -> dict[str, float]:
    """Error and coverage on unseen areas, against one band for every size."""
    fit = [r for r in rows if r.active_months >= MIN_ACTIVE_MONTHS]
    y = np.array([r.per_day for r in fit])
    size = np.array([size_class(r.max_kw) for r in fit], dtype=np.float64)
    scored = np.array([r.active_months >= SCORED_MIN_MONTHS for r in fit])
    areas = np.array([_area(r) for r in fit])
    names = np.unique(areas)
    if len(names) < FOLDS:
        raise ValueError(f"only {len(names)} areas: too few to hold any out")
    errors, plain_errors, inside = [], [], []
    for seed in range(repeats):
        order = np.random.RandomState(seed).permutation(len(names))
        fold_of = {str(n): int(order[i]) % FOLDS for i, n in enumerate(names)}
        fold = np.array([fold_of[str(a)] for a in areas])
        band = np.full((len(y), 3), np.nan)
        plain = np.full((len(y), 3), np.nan)
        for k in range(FOLDS):
            train, test = fold != k, fold == k
            plain[test] = np.quantile(y[train], QUANTILES)
            for s in np.unique(size):
                band[test & (size == s)] = np.quantile(y[train & (size == s)], QUANTILES)
        errors.append(_pinball(y[scored], band[scored]))
        plain_errors.append(_pinball(y[scored], plain[scored]))
        inside.append(np.mean((y >= band[:, 0]) & (y <= band[:, 2]), where=scored))
    return {
        "error": round(float(np.mean(errors)), 3),
        "plain_error": round(float(np.mean(plain_errors)), 3),
        "inside_share": round(float(np.mean(inside)), 3),
        "scored_chargers": int(scored.sum()),
        "areas": len(names),
    }


def first_year_share(rows: Sequence[ChargerYear]) -> tuple[float, int]:
    """First-year sales as a share of an open charger's, in the same months.

    Compared within one calendar year, so growth in the number of EVs does not
    pass itself off as a charger settling in. Returns (1.0, n) when there are
    too few young chargers to say.
    """
    shares: list[float] = []
    weights: list[int] = []
    young_total = 0
    for kw in SIZE_CLASSES:
        same = [r for r in rows if size_class(r.max_kw) == kw]
        old = [r.per_day for r in same if r.age_months >= 0 and r.active_months]
        young = [r for r in same if r.age_months < 0 and r.first_year_kwh]
        if not old or not young:
            continue
        by_age: dict[int, list[float]] = {}
        for r in young:
            for age, kwh in r.first_year_kwh:
                by_age.setdefault(age, []).append(kwh / DAYS_PER_MONTH)
        shares.append(float(np.mean([np.mean(v) for v in by_age.values()]) / np.mean(old)))
        weights.append(len(young))
        young_total += len(young)
    if young_total < MIN_RAMP_CHARGERS:
        return 1.0, young_total
    share = float(np.average(shares, weights=weights))
    return round(min(1.0, max(0.05, share)), 2), young_total


def fit(
    rows: Sequence[ChargerYear], *, window: tuple[str, str], states: Sequence[int]
) -> dict[str, Any]:
    """The params row. Raises when a size has too few chargers to describe."""
    sized = [r for r in rows if size_class(r.max_kw) is not None]
    mature = [r for r in sized if r.age_months >= 0]
    classes = []
    for kw in SIZE_CLASSES:
        same = [r for r in mature if size_class(r.max_kw) == kw]
        running = [r.per_day for r in same if r.active_months >= MIN_ACTIVE_MONTHS]
        if len(running) < MIN_CLASS_CHARGERS:
            raise ValueError(f"only {len(running)} running {kw:g} kW chargers")
        p10, p50, p90 = np.quantile(running, QUANTILES)
        classes.append(
            {
                "box_kw": kw,
                "p10": round(float(p10), 1),
                "p50": round(float(p50), 1),
                "p90": round(float(p90), 1),
                "chargers": len(running),
                "removed": len(same) - len(running),
            }
        )
    share, young = first_year_share(sized)
    return {
        "model_version": MODEL_VERSION,
        "window": list(window),
        "states": list(states),
        "classes": classes,
        "ramp": [share, 1.0] if share < 1.0 else [1.0],
        "ramp_chargers": young,
        "min_active_months": MIN_ACTIVE_MONTHS,
        "holdout": holdout(mature),
    }


def gate(params: dict[str, Any]) -> list[str]:
    """Why this fit may not be released. Empty means it may."""
    h = params["holdout"]
    problems = []
    if not h["error"] < h["plain_error"]:
        problems.append(
            f"error {h['error']} does not beat one average for all sizes {h['plain_error']}"
        )
    lo, hi = INSIDE_RANGE
    if not lo <= h["inside_share"] <= hi:
        problems.append(f"{h['inside_share']:.0%} fell inside the range, wanted {lo:.0%}-{hi:.0%}")
    return problems
