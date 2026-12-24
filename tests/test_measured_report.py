"""The customer report built on measured usage, and the rules it must keep."""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterator
from dataclasses import replace

import pytest
from sqlalchemy import MetaData, PrimaryKeyConstraint, create_engine
from sqlalchemy.orm import Session

from app.domain.context.poi import PoiGravity
from app.domain.context.roads import RoadFeatures
from app.domain.context.settlement import NearestTown, build_town_query, parse_nearest_town
from app.domain.demand.usage import UnsupportedChargerError, UsageModel, model_from_params
from app.domain.report.assemble import (
    USAGE_STATEMENT,
    CompetitorContext,
    CpoOption,
    ReportSpec,
    assemble_report,
    recent_registrations,
    state_ev_tariff,
)
from app.domain.report.payload import ReportPayload
from app.domain.roi.engine import Capex, CpoTerms
from app.models import Base
from app.models.tariffs import ElectricityTariff
from app.models.vahan import VahanEvRegistration, VahanMonthlyRegistration
from tests.test_usage_model import PARAMS

DISTRICT = 565
KERALA, TAMIL_NADU = 32, 33


@pytest.fixture
def model() -> UsageModel:
    return model_from_params(PARAMS)


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(
        engine,
        tables=[
            VahanEvRegistration.__table__,
            ElectricityTariff.__table__,
        ],
    )
    # Its first-day check uses EXTRACT, which SQLite cannot parse; a copy of the
    # table without the checks serves these reads.
    monthly = VahanMonthlyRegistration.__table__.to_metadata(MetaData())
    monthly.constraints = {c for c in monthly.constraints if isinstance(c, PrimaryKeyConstraint)}
    for column in monthly.columns:
        column.foreign_keys.clear()
    monthly.create(engine)
    with Session(engine) as s:
        for i, (period, count) in enumerate((("2025", 9000), ("2026", 8000)), start=1):
            s.add(
                VahanEvRegistration(
                    id=i,
                    lgd_district_code=DISTRICT,
                    lgd_state_code=KERALA,
                    snapshot_date=dt.date(2026, 8, 18),
                    period=period,
                    fuel_category="PURE EV",
                    vehicle_class="TOTAL",
                    count=count,
                    source_sha256="0" * 64,
                )
            )
        for state in (KERALA, TAMIL_NADU):
            s.add(
                ElectricityTariff(
                    lgd_state_code=state,
                    discom="D",
                    consumer_category="EV",
                    ev_specific=True,
                    energy_paise_per_kwh=700,
                    demand_paise_per_kva_month=0,
                    effective_from=dt.date(2024, 4, 1),
                    order_number="X",
                    source_pdf="x.pdf",
                )
            )
        s.flush()
        yield s


SPEC = ReportSpec(
    report_id="CW32-TEST",
    demo=False,
    name="Test plot",
    line="Test road",
    district_name="Thiruvananthapuram",
    lgd_district_code=DISTRICT,
    lgd_state_code=KERALA,
    lat=8.5,
    lng=76.9,
    archetype="not used",
    archetype_hand_assigned=False,
    connectors=2,
    guns_per_box=2,
    rated_kw_each=30.0,
    selling_paise_per_kwh=2200,
    capex=Capex(hardware_paise=60_000_000),
    rent_paise_per_month=0,
    anchor_kwh_year=48_000.0,
    anchor_paise_per_kwh=1800,
)
ROADS = RoadFeatures("primary", "SH 1", 20.0, False, 2, nearest_junction_m=80.0, searched=True)
POIS = PoiGravity(
    counts={500: {}, 1000: {"food": 4}, 3000: {}}, dwell_anchor_score=5.0, dwell_anchors=("Mall",)
)
COMPETITORS = CompetitorContext(
    2, 3, 1, (), "Open Charge Map — may be incomplete", within_10km=6, may_be_incomplete=True
)


def _report(session: Session, model: UsageModel, spec: ReportSpec = SPEC) -> ReportPayload:
    return assemble_report(
        session,
        spec,
        None,
        roads=ROADS,
        pois=POIS,
        competitors=COMPETITORS,
        town=NearestTown("Attingal", 4200),
        usage=model,
    ).payload


def test_the_forecast_describes_one_two_gun_box(session: Session, model: UsageModel) -> None:
    p = _report(session, model)
    assert (p.hardware.boxes, p.hardware.guns_per_box, p.hardware.box_kw) == (1, 2, 60)
    # 90 kWh a day out of 60 kW x 24 h, whatever the number of guns.
    assert p.predicted.p50 == pytest.approx(90 / 1440, abs=1e-4)
    central = next(s for s in p.financials.scenarios if s.label.startswith("P50"))
    assert central.kwh_year == pytest.approx(90 * 365, abs=2)


def test_it_never_says_build(session: Session, model: UsageModel) -> None:
    generous = replace(SPEC, selling_paise_per_kwh=3000)
    p = _report(session, model, generous)
    assert p.margin_of_safety_pp >= 0
    assert p.verdict.value == "conditional"
    assert "12 of the 72 chargers" in p.verdict.reason


def test_a_typical_charger_that_cannot_pay_its_bills_is_a_no(
    session: Session, model: UsageModel
) -> None:
    p = _report(session, model, replace(SPEC, rent_paise_per_month=20_000_000))
    assert p.verdict.value == "dont"


def test_outside_kerala_the_range_is_marked_not_tested(session: Session, model: UsageModel) -> None:
    p = _report(session, model, replace(SPEC, lgd_state_code=TAMIL_NADU))
    assert p.predicted.basis is not None and p.predicted.basis.tested_here is False
    assert p.verdict.value == "conditional"
    assert "no measured usage from this state" in p.verdict.reason
    assert next(r for r in p.ledger if r.item == "Sales forecast").unverified


def test_the_basis_prints_what_was_left_out(session: Session, model: UsageModel) -> None:
    b = _report(session, model).predicted.basis
    assert b is not None
    assert b.statement == USAGE_STATEMENT
    assert (b.chargers, b.removed, b.inside_share_pct) == (60, 12, 80)


def test_the_supplier_is_never_named_and_no_wider_claim_is_made(
    session: Session, model: UsageModel
) -> None:
    text = json.dumps(_report(session, model).model_dump(), ensure_ascii=False).lower()
    assert model.suppliers
    for supplier in model.suppliers:
        assert supplier.lower() not in text
    for claim in ("google", "all india", "networks", "synthetic", "stopgap", "placeholder"):
        assert claim not in text, claim


def test_recommending_the_supplier_is_disclosed(session: Session, model: UsageModel) -> None:
    named = replace(SPEC, cpo_options=(CpoOption("Acme Charge", False, CpoTerms(), True),))
    p = assemble_report(
        session,
        named,
        None,
        roads=ROADS,
        pois=POIS,
        competitors=COMPETITORS,
        presence={},
        usage=model,
    ).payload
    assert any(d.startswith("Acme Charge") and "supplied usage" in d for d in p.disclosures)


def test_every_check_says_what_it_does(session: Session, model: UsageModel) -> None:
    p = _report(session, model)
    use = {f.label: f.use for f in p.site_facts}
    assert None not in use.values()
    # Tested on real stations; none of them made the forecast better.
    assert "forecast" not in use.values()
    assert use["Nearest junction"] == "checked"
    assert use["Distance to nearest city"] == "checked"
    assert use["EV tariff, energy"] == "costs"
    assert use["Speed limit"] == "not_checked"
    assert use["AADT traffic count"] == "not_checked"


def test_no_operator_terms_are_invented(session: Session, model: UsageModel) -> None:
    p = _report(session, model)
    assert p.cpo == []
    assert not any(r.item in ("Operator footprint", "Operator comparison") for r in p.ledger)


def test_later_growth_is_a_labelled_assumption(session: Session, model: UsageModel) -> None:
    p = _report(session, model)
    g = p.financials.growth_scenario
    central = next(s for s in p.financials.scenarios if s.label.startswith("P50"))
    assert g is not None and central.plain is not None
    assert g.kwh_day_final == pytest.approx(90 * 1.1**5, abs=1)
    assert g.cash_paise_year_final > central.plain.cash_paise_year


def test_two_boxes_are_refused_rather_than_doubled(session: Session, model: UsageModel) -> None:
    with pytest.raises(UnsupportedChargerError):
        _report(session, model, replace(SPEC, connectors=4))


def test_a_report_without_a_model_is_refused(session: Session) -> None:
    with pytest.raises(ValueError, match="demand model"):
        assemble_report(session, SPEC, None, roads=None, pois=None, competitors=COMPETITORS)


def test_a_small_connection_pays_the_low_tension_rate(session: Session, model: UsageModel) -> None:
    def rate(category: str, paise: int, start: dt.date) -> ElectricityTariff:
        return ElectricityTariff(
            lgd_state_code=KERALA,
            discom="D",
            consumer_category=category,
            ev_specific=True,
            energy_paise_per_kwh=paise,
            demand_paise_per_kva_month=0,
            effective_from=start,
            order_number="Y",
            source_pdf="y.pdf",
        )

    # The high-tension order is the newer one, which used to win on date alone.
    session.add(rate("LT-X EV", 715, dt.date(2024, 12, 5)))
    session.add(rate("HT-VI EV", 700, dt.date(2025, 4, 1)))
    session.flush()
    assert _report(session, model).financials.energy_tariff_paise_kwh == 715
    on = dt.date(2026, 12, 1)
    for kva, paise in ((67.0, 715), (150.0, 700), (None, 700)):
        row = state_ev_tariff(session, KERALA, on, kva=kva)
        assert row is not None and row.energy_paise_per_kwh == paise


def test_no_unexplained_words_in_the_sources(session: Session, model: UsageModel) -> None:
    p = _report(session, model)
    assert not any("archetype" in r.source for r in [*p.site_facts, *p.ledger])


# --- twelve full months against twelve ------------------------------------------------


def _month(s: Session, month: dt.date, count: int, snapshot: dt.date, id_: int) -> None:
    s.add(
        VahanMonthlyRegistration(
            id=id_,
            geography="district",
            lgd_district_code=DISTRICT,
            lgd_state_code=KERALA,
            snapshot_date=snapshot,
            month=month,
            breakdown="vehicle_category",
            label="LMV",
            fuel_scope="EV",
            count=count,
            source_sha256="0" * 64,
        )
    )


def _fill(s: Session) -> None:
    old, new = dt.date(2026, 11, 11), dt.date(2026, 12, 21)
    n = iter(range(100, 300))
    for year, count in ((2024, 100), (2025, 100), (2026, 150)):
        for m in range(1, 13):
            _month(s, dt.date(year, m, 1), count, old, next(n))
    # The later campaign re-read only 2026: November went up, December is part-filled.
    for m in range(1, 13):
        _month(s, dt.date(2026, m, 1), 200 if m == 11 else 60 if m == 12 else 150, new, next(n))
    s.flush()


def test_recent_registrations_merge_snapshots_and_drop_the_open_month(session: Session) -> None:
    _fill(session)
    r = recent_registrations(session, DISTRICT)
    assert r is not None
    assert r.through_month == "2026-11"
    assert r.last_12 == 100 + 150 * 10 + 200  # Dec 2025, Jan-Oct, Nov as re-read
    assert r.prior_12 == 1200


def test_recent_registrations_need_two_whole_years(session: Session) -> None:
    assert recent_registrations(session, DISTRICT) is None


def test_the_growth_row_uses_full_months(session: Session, model: UsageModel) -> None:
    _fill(session)
    p = _report(session, model)
    row = next(f for f in p.site_facts if f.label == "EV growth, year on year")
    assert "12 months to 2026-11" in row.value
    assert row.unverified is False
    assert p.demand.recent is not None


# --- the nearest town ------------------------------------------------------------------


def test_the_nearest_named_town_wins() -> None:
    body = {
        "elements": [
            {"lat": 8.9, "lon": 76.9, "tags": {"place": "city", "name": "Far"}},
            {"lat": 8.51, "lon": 76.9, "tags": {"place": "town", "name": "ന", "name:en": "Near"}},
            {"lat": 8.5, "lon": 76.9, "tags": {"place": "town"}},
        ]
    }
    town = parse_nearest_town(body, 8.5, 76.9)
    assert town is not None and town.name == "Near"
    assert town.distance_m == pytest.approx(1112, abs=5)


@pytest.mark.parametrize("body", [None, {}, {"elements": []}, {"elements": ["x", {"lat": 1}]}])
def test_no_town_is_none(body: object) -> None:
    assert parse_nearest_town(body, 8.5, 76.9) is None


def test_the_town_query_asks_for_place_nodes() -> None:
    assert '"place"~"^(city|town)$"' in build_town_query(8.5, 76.9)
