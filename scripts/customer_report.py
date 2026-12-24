"""Make a real customer report from a saved pin, in two steps.

    python -m scripts.customer_report draft --site <uuid> --box-kw 60 --name "Plot at Aluva"
    python -m scripts.customer_report publish data/private/reports/<id>.json

``draft`` assembles the report, prints what to review, and saves it to a
git-ignored file. It writes nothing to the database. ``publish`` stores that
exact file: it logs the forecast in ``predictions`` (AGENTS.md rule 5), saves
the report, and prints the private link. A published customer report can never
be changed; a correction is a new draft with a new id.

What this never does: call Google, name a source of the usage data, or invent
an operator's terms. Roads, amenities and the nearest town come from
OpenStreetMap; anything that cannot be fetched prints as "not assessed".
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TypeVar

import httpx

from app.db import SessionLocal
from app.domain.context.overpass import OverpassClient
from app.domain.context.poi import fetch_poi_gravity
from app.domain.context.roads import fetch_road_features
from app.domain.context.settlement import fetch_nearest_town
from app.domain.demand.store import latest_usage_model
from app.domain.report.assemble import ReportSpec, assemble_report
from app.domain.report.payload import ReportPayload
from app.domain.report.site_answers import latest_answers
from app.domain.report.site_details import latest_details
from app.domain.report.store import save_report
from app.domain.report.teaser import (
    CABLE_PAISE_PER_M,
    CIVIL_PAISE,
    DISCOM_CONNECTION_PAISE,
    NEW_TRANSFORMER_PAISE,
    RENT_PAISE_PER_MONTH,
    SELLING_PAISE_PER_KWH,
    SIGNAGE_CANOPY_PAISE,
)
from app.domain.roi.engine import DEFAULT_POWER_FACTOR, MANAGED_PEAK_FACTOR, Capex
from app.models.predictions import Prediction
from app.models.reference import District, State
from app.models.site import Site
from app.models.site_answers import SiteAnswers

DRAFTS = Path("data/private/reports")
#: ₹10,000 a kW: the ₹6.0 L per 60 kW box the rest of the product assumes.
HARDWARE_PAISE_PER_KW = 1_000_000
#: What each size is normally sold with.
USUAL_GUNS = {30.0: 1, 60.0: 2}
#: A contract volume in proportion to one box, for the "what would help" row.
ANCHOR_KWH_YEAR_PER_KW = 800.0
ANCHOR_PAISE_PER_KWH = 1800
PAISE_PER_LAKH = 10_000_000

T = TypeVar("T")


def new_report_id(state_code: int) -> str:
    """Unguessable: the id is the only thing protecting a customer's report."""
    return f"CW{state_code}-{secrets.token_hex(12).upper()}"


def to_confirm(args: argparse.Namespace, saved: SiteAnswers | None) -> list[str]:
    """What the visitor said about the transformer, for the owner to check with
    them. Never applied here: anybody can answer for a pin, two people can pick
    the same one, and a transformer nearby is not spare capacity on it. The flags
    are what puts an answer into a paid report."""
    if saved is None:
        return []
    said: list[str] = []
    if args.transformer_m is None and saved.transformer_distance_m is not None:
        metres = f"{saved.transformer_distance_m:g}"
        said.append(f"transformer {metres} m away: if right, add --transformer-m {metres}")
    if not args.has_transformer and saved.transformer_kva is not None:
        needed_kva = args.box_kw / DEFAULT_POWER_FACTOR * MANAGED_PEAK_FACTOR
        size = f"transformer of {saved.transformer_kva:g} kVA"
        said.append(
            f"{size}: if the DISCOM confirms spare capacity, add --has-transformer"
            if saved.transformer_kva >= needed_kva
            else f"{size}: too small for the ~{needed_kva:.0f} kVA this charger needs"
        )
    return [f"{line} (answered {saved.answered_at:%d %b %Y})" for line in said]


def build_spec(
    args: argparse.Namespace, site: Site, district: District, state: State
) -> ReportSpec:
    assert site.lat is not None and site.lng is not None
    guns = args.guns or USUAL_GUNS.get(args.box_kw, 1)
    hardware = (
        round(args.hardware_lakh * PAISE_PER_LAKH)
        if args.hardware_lakh is not None
        else round(args.box_kw * HARDWARE_PAISE_PER_KW)
    )
    return ReportSpec(
        report_id=new_report_id(state.lgd_state_code),
        demo=False,
        name=args.name,
        line=args.line or f"{district.name}, {state.name.title()}",
        district_name=district.name,
        lgd_district_code=district.lgd_district_code,
        lgd_state_code=state.lgd_state_code,
        lat=site.lat,
        lng=site.lng,
        archetype="not used",
        archetype_hand_assigned=False,
        connectors=guns,
        guns_per_box=guns,
        rated_kw_each=args.box_kw / guns,
        selling_paise_per_kwh=round(args.price * 100) if args.price else SELLING_PAISE_PER_KWH,
        capex=Capex(
            hardware_paise=hardware,
            civil_paise=CIVIL_PAISE,
            transformer_paise=0 if args.has_transformer else NEW_TRANSFORMER_PAISE,
            discom_connection_paise=DISCOM_CONNECTION_PAISE
            + round((args.transformer_m or 0) * CABLE_PAISE_PER_M),
            signage_canopy_paise=SIGNAGE_CANOPY_PAISE,
        ),
        rent_paise_per_month=(
            RENT_PAISE_PER_MONTH if args.rent is None else round(args.rent * 100)
        ),
        anchor_kwh_year=args.box_kw * ANCHOR_KWH_YEAR_PER_KW,
        anchor_paise_per_kwh=ANCHOR_PAISE_PER_KWH,
        data_tier=site.data_tier or 2,
        transformer_distance_m=args.transformer_m,
    )


def _fetch(what: str, call: Callable[[], T]) -> T | None:
    """The free map server drops requests when it is busy, so ask three times."""
    for pause in (5, 15, None):
        try:
            return call()
        except (httpx.HTTPError, ValueError) as exc:
            if pause is None:
                print(f"{what}: not available ({type(exc).__name__}) - prints as 'not assessed'")
            else:
                time.sleep(pause)
    return None


def review(p: ReportPayload) -> str:
    """What to read before publishing."""
    b, uses = p.predicted.basis, [f.use for f in p.site_facts]
    box = p.hardware.box_kw or 0
    lines = [
        f"report      {p.report_id}",
        f"site        {p.site.name} - {p.site.line}",
        f"charger     {p.hardware.boxes} x {box:g} kW, {p.hardware.guns_per_box} gun(s)",
        f"verdict     {p.verdict.value}: {p.verdict.reason}",
        f"breakeven   {p.breakeven.kwh_day:.0f} kWh a day",
        "forecast    "
        + " / ".join(
            f"{v * box * 24:.0f}" for v in (p.predicted.p10, p.predicted.p50, p.predicted.p90)
        )
        + " kWh a day (low / middle / high)",
        f"basis       {b.statement if b else 'none'}"
        + ("" if b is None or b.tested_here else " NOT TESTED IN THIS STATE"),
        f"competitors {p.competitors.within_3km} within 3 km ({p.competitors.source})",
        f"checks      {uses.count('costs')} used in costs, {uses.count('checked')} checked only, "
        f"{uses.count('not_checked')} not checked yet",
        "money       "
        + ", ".join(
            f"{s.label.split(' ')[0]} {s.plain.cash_paise_month / 100:,.0f} rupees a month"
            for s in p.financials.scenarios
            if s.plain
        ),
    ]
    return "\n".join(lines)


def draft(args: argparse.Namespace) -> int:
    with SessionLocal() as session:
        site = session.get(Site, args.site)
        if site is None or site.lat is None or site.lng is None:
            print("no such saved pin, or it has no coordinates")
            return 1
        district = session.get(District, site.lgd_district_code)
        if district is None:
            print("the pin has no district, so there is no tariff to price it with")
            return 1
        state = session.get(State, district.lgd_state_code)
        assert state is not None
        usage = latest_usage_model(session)
        if usage is None:
            print("no fitted model stored - run scripts.fit_usage_model --write first")
            return 1
        for line in to_confirm(args, latest_answers(session, [args.site]).get(args.site)):
            print(f"NOT used yet, a visitor said: {line}")
        spec = build_spec(args, site, district, state)
        details = latest_details(session, site.site_id)
        if args.rent is None and (details is None or details.stated_rent_paise is None):
            print(
                f"rent        our {RENT_PAISE_PER_MONTH / 100:,.0f} rupees a month. The customer's "
                "WhatsApp message says if they chose another: add --rent (and --price)"
            )

        roads = pois = town = None
        if not args.offline:
            client = OverpassClient()
            lat, lng = spec.lat, spec.lng
            roads = _fetch("roads", lambda: fetch_road_features(client, lat, lng))
            pois = _fetch("amenities", lambda: fetch_poi_gravity(client, lat, lng))
            town = _fetch("nearest town", lambda: fetch_nearest_town(client, lat, lng))
        assembled = assemble_report(
            session,
            replace(spec, details=details),
            None,
            roads=roads,
            pois=pois,
            town=town,
            usage=usage,
        )
    band = assembled.prediction
    DRAFTS.mkdir(parents=True, exist_ok=True)
    path = DRAFTS / f"{spec.report_id}.json"
    path.write_text(
        json.dumps(
            {
                "site_id": str(args.site),
                "model_version": band.model_version,
                "band": [
                    band.kwh_per_connector_day_p10,
                    band.kwh_per_connector_day_p50,
                    band.kwh_per_connector_day_p90,
                ],
                "payload": assembled.payload.model_dump(mode="json"),
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(review(assembled.payload))
    print(f"\nsaved {path}\nnothing is live yet. To publish: customer_report publish {path}")
    return 0


def publish(args: argparse.Namespace) -> int:
    saved = json.loads(args.file.read_text(encoding="utf-8"))
    payload = ReportPayload.model_validate(saved["payload"])
    if payload.demo:
        print("refusing: this is a demo payload")
        return 1
    site_id = uuid.UUID(saved["site_id"])
    economics = payload.provenance[0].value
    p10, p50, p90 = saved["band"]
    with SessionLocal() as session:
        session.add(
            Prediction(
                site_id=site_id,
                model_version=saved["model_version"],
                economics_version=economics,
                predicted_p10=p10,
                predicted_p50=p50,
                predicted_p90=p90,
                is_demo=False,
            )
        )
        save_report(
            session,
            payload,
            site_id=site_id,
            model_version=saved["model_version"],
            economics_version=economics,
        )
        session.commit()
    print(f"published. Private link path: /report/{payload.report_id}")
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    d = commands.add_parser("draft", help="assemble and save for review; database untouched")
    d.add_argument("--site", type=uuid.UUID, required=True, help="site_id of the saved pin")
    d.add_argument("--name", required=True, help="what the customer calls the site")
    d.add_argument("--line", help="second line; default: district, state")
    d.add_argument("--box-kw", type=float, choices=[30.0, 60.0], required=True)
    d.add_argument("--guns", type=int, choices=[1, 2], help="default: 2 on 60 kW, 1 on 30 kW")
    d.add_argument("--rent", type=float, help="rupees a month; the customer's own answer wins")
    d.add_argument("--price", type=float, help="selling price, rupees a unit")
    d.add_argument("--hardware-lakh", type=float, help="quoted charger price")
    d.add_argument("--transformer-m", type=float, help="metres to the transformer")
    d.add_argument("--has-transformer", action="store_true", help="existing one covers the load")
    d.add_argument("--offline", action="store_true", help="skip OpenStreetMap")
    d.set_defaults(run=draft)

    u = commands.add_parser("publish", help="store a reviewed draft and make its link live")
    u.add_argument("file", type=Path)
    u.set_defaults(run=publish)

    args = parser.parse_args()
    return int(args.run(args))


if __name__ == "__main__":
    sys.exit(main())
