"""Fit the measured-usage demand model from the private usage files.

    python -m scripts.fit_usage_model            # fit, test, print; writes nothing
    python -m scripts.fit_usage_model --supplier NAME --write    # append it

Reads ``data/private/usage/{chargers,monthly_usage}.csv`` (git-ignored).
Refuses to write a fit that fails the release gate.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path

from app.domain.demand.usage_fit import WINDOW_MONTHS, ChargerYear, fit, gate, size_class

PRIVATE = Path("data/private/usage")
KERALA_LGD = 32
KERALA_NAMES = {"kerala", "keralam"}


def _index(month: str) -> int:
    return int(month[:4]) * 12 + int(month[5:7]) - 1


def _label(index: int) -> str:
    return f"{index // 12}-{index % 12 + 1:02d}"


def _number(raw: str) -> float | None:
    try:
        return float(raw)
    except ValueError:
        return None


def read_rows(directory: Path, last_month: str) -> list[ChargerYear]:
    """One row per Kerala DC charger that has ever sold anything."""
    end = _index(last_month)
    start = end - WINDOW_MONTHS + 1
    sales: dict[str, dict[int, float]] = defaultdict(dict)
    with (directory / "monthly_usage.csv").open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            month = _index(r["month"])
            sales[r["identity"]][month] = sales[r["identity"]].get(month, 0.0) + float(
                r["total_energy"]
            )

    rows = []
    with (directory / "chargers.csv").open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            kw, lat, lng = (_number(r[k]) for k in ("maxOutputPower", "latitude", "longitude"))
            months = sales.get(r["identity"])
            if (
                r["chargerType"] != "DC"
                or r["state"].strip().lower() not in KERALA_NAMES
                or kw is None
                or lat is None
                or lng is None
                or not (8 < lat < 13 and 74.5 < lng < 77.7)
                or size_class(kw) is None
                or not months
            ):
                continue
            first = min(months)
            if first > end:
                continue
            window = [v for m, v in months.items() if start <= m <= end]
            rows.append(
                ChargerYear(
                    max_kw=kw,
                    lat=lat,
                    lng=lng,
                    age_months=start - 1 - first,
                    active_months=len(window),
                    kwh=sum(window),
                    first_year_kwh=tuple(
                        (m - first, v) for m, v in sorted(months.items()) if start <= m <= end
                    )
                    if first >= start
                    else (),
                )
            )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=PRIVATE)
    parser.add_argument("--last-month", help="last full month, YYYY-MM; default: last month")
    parser.add_argument(
        "--supplier",
        action="append",
        default=[],
        help="operator whose records these are; stored privately, needed to disclose it",
    )
    parser.add_argument("--write", action="store_true", help="append the fit to demand_models")
    args = parser.parse_args()

    if args.write and not args.supplier:
        parser.error("--write needs --supplier, or reports could not disclose it")

    today = dt.date.today()
    last = args.last_month or _label(today.year * 12 + today.month - 2)
    rows = read_rows(args.dir, last)
    params = fit(
        rows,
        window=(_label(_index(last) - WINDOW_MONTHS + 1), last),
        states=(KERALA_LGD,),
    )
    params["suppliers"] = args.supplier
    print(json.dumps(params, indent=2))
    problems = gate(params)
    if problems:
        print("NOT RELEASABLE: " + "; ".join(problems))
        return 1
    print("release gate passed")
    if not args.write:
        print("dry run - rerun with --write to store it")
        return 0

    from app.db import SessionLocal
    from app.domain.demand.store import save_usage_model

    digest = hashlib.sha256((args.dir / "monthly_usage.csv").read_bytes()).hexdigest()
    with SessionLocal() as session:
        save_usage_model(session, params, source_sha256=digest)
        session.commit()
    print("stored in demand_models")
    return 0


if __name__ == "__main__":
    sys.exit(main())
