"""The console's data pages: All data, Forecast, VAHAN by month, Reports, Spend."""

from __future__ import annotations

import datetime as dt
import uuid
from collections.abc import Iterator

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import MetaData, PrimaryKeyConstraint, create_engine, text
from sqlalchemy.orm import Session

from app.api.internal import explore, forecast, outputs
from app.api.internal.vahan import vahan_monthly
from app.config import Settings
from app.models import Base
from app.models.api_usage import ApiUsageEvent
from app.models.demand_model import DemandModel
from app.models.predictions import Prediction
from app.models.report import Report
from app.models.vahan import VahanMonthlyRegistration
from tests.test_usage_model import PARAMS

KERALA = 32


@pytest.fixture
def session() -> Iterator[Session]:
    """Plain copies of the tables: no foreign keys, checks or map types, which
    SQLite cannot hold. Only reads are under test."""
    engine = create_engine("sqlite://")
    bare = MetaData()
    names = {d.from_sql.split(" ", 1)[0] for d in explore.DATASETS} | {
        *("districts", "states", "chargers", "stations", "cpos", "data_sources"),
        *("demand_models", "reports", "report_pdfs", "api_usage_events"),
    }
    for name in sorted(names):
        table = Base.metadata.tables[name].to_metadata(bare)
        table.constraints = {c for c in table.constraints if isinstance(c, PrimaryKeyConstraint)}
        table.indexes.clear()
        for column in list(table.columns):
            column.foreign_keys.clear()
            if column.name in ("geom", "archive"):
                table._columns.remove(column)
    bare.create_all(engine)
    with Session(engine) as s:
        s.execute(text("INSERT INTO states (lgd_state_code, name) VALUES (32, 'KERALA')"))
        s.execute(
            text(
                "INSERT INTO districts (lgd_district_code, name, state_name, lgd_state_code) "
                "VALUES (1, 'Kollam', 'KERALA', 32), (2, 'Idukki', 'KERALA', 32)"
            )
        )
        yield s


_next = iter(range(1, 1_000_000))


def _month(
    s: Session, month: dt.date, evs: int, snap: dt.date, *, label: str = "2WN", district: int = 1
) -> None:
    maker = label.startswith("MAKER")
    s.add(
        VahanMonthlyRegistration(
            id=next(_next),
            geography="state" if maker else "district",
            lgd_district_code=None if maker else district,
            lgd_state_code=KERALA,
            snapshot_date=snap,
            month=month,
            breakdown="maker" if maker else "vehicle_category",
            label=label,
            fuel_scope="EV",
            count=evs,
            source_sha256="0" * 64,
        )
    )


OLD, NEW = dt.date(2026, 11, 11), dt.date(2026, 12, 21)


def _two_readings(s: Session) -> None:
    """Three years read in November, then the current year again in December."""
    for year in (2024, 2025, 2026):
        for m in range(1, 13):
            open_or_future = year == 2026 and m >= 11
            _month(s, dt.date(year, m, 1), 0 if open_or_future else 100, OLD)
    for m in range(1, 13):
        _month(s, dt.date(2026, m, 1), 7 if m == 12 else 200, NEW)
        _month(s, dt.date(2026, m, 1), 7 if m == 12 else 90, NEW, label="MAKER A")
    s.flush()


# --- VAHAN by month ----------------------------------------------------------


def test_the_newest_reading_of_each_month_wins_and_the_open_month_is_not_counted(
    session: Session,
) -> None:
    _two_readings(session)
    out = vahan_monthly(session)
    assert (out.snapshot_date, out.first_month, out.last_month) == (NEW, "2025-12", "2026-11")
    kerala = out.states[0]
    assert len(kerala.months) == 36
    assert [p.month for p in kerala.months if p.partial] == ["2026-12"]
    # Dec 2025 (old reading) + Jan-Nov 2026 (new reading), never both.
    assert kerala.last_12 == 100 + 11 * 200
    assert kerala.prior_12 == 1200
    assert kerala.growth_pct == 91.7
    assert [(d.district, d.last_12, d.growth_pct) for d in out.districts] == [
        ("Kollam", 2300, 91.7)
    ]
    assert [(c.label, c.evs) for c in out.categories] == [("2WN", 2300)]
    assert [(c.label, c.evs) for c in out.makers] == [("MAKER A", 990)]


def test_a_district_without_a_newer_reading_keeps_its_older_one(session: Session) -> None:
    _two_readings(session)
    for year in (2024, 2025, 2026):
        for m in range(1, 13):
            _month(session, dt.date(year, m, 1), 10, OLD, district=2)
    session.flush()
    out = vahan_monthly(session)
    assert [(d.district, d.last_12) for d in out.districts] == [("Kollam", 2300), ("Idukki", 120)]
    assert out.states[0].last_12 == 2420
    assert [p.month for p in out.states[0].months if p.partial] == ["2026-12"]


def test_months_not_reached_yet_are_not_drawn_as_zero(session: Session) -> None:
    for m in range(1, 13):
        _month(session, dt.date(2026, m, 1), 50 if m < 11 else 0, OLD)
    session.flush()
    out = vahan_monthly(session)
    assert [p.month for p in out.states[0].months][-1] == "2026-11"
    # Ten full months are not a year, so no yearly total is claimed.
    assert out.last_month is None
    assert out.states[0].growth_pct is None


def test_no_monthly_data_is_an_empty_answer(session: Session) -> None:
    assert vahan_monthly(session).states == []


# --- All data ----------------------------------------------------------------


def test_every_dataset_can_be_listed_opened_searched_and_filtered(session: Session) -> None:
    _two_readings(session)
    listed = explore.datasets(session)
    assert [d.key for d in listed] == [d.key for d in explore.DATASETS]
    for d in explore.DATASETS:
        rows = explore.dataset_rows(d.key, q="zzz", state=KERALA, page=1, session=session)
        assert rows.columns == [h for h, _ in d.columns]
        opened = explore.dataset_rows(d.key, q="", state=None, page=1, session=session)
        assert opened.total == next(x.rows for x in listed if x.key == d.key)


def test_paging_and_search(session: Session) -> None:
    _two_readings(session)

    def get(**k: object) -> explore.DatasetRows:
        args = {"q": "", "state": None, "page": 1, **k}
        return explore.dataset_rows("vahan-monthly", session=session, **args)  # type: ignore[arg-type]

    first, last = get(), get(page=2)
    assert (first.total, first.pages, len(first.rows), len(last.rows)) == (60, 2, 50, 10)
    assert get(q="kollam").total == 48
    assert get(q="maker a").total == 12
    assert get(state=33).total == 0
    # A wildcard typed by a person is just a character.
    assert get(q="%").total == 0


def test_an_unknown_dataset_is_refused(session: Session) -> None:
    with pytest.raises(HTTPException) as e:
        explore.dataset_rows("owner_accounts", q="", state=None, page=1, session=session)
    assert e.value.status_code == 404


def test_owners_private_tables_and_archives_are_never_offered() -> None:
    for d in explore.DATASETS:
        sql = (d.from_sql + " ".join(expr for _, expr in d.columns)).lower()
        for private in ("owner_", "site_details", "archive", "password", "phone_number"):
            assert private not in sql, d.key


# --- Forecast and plan -------------------------------------------------------


def test_the_forecast_page_shows_the_newest_fit(session: Session) -> None:
    settings = Settings(whatsapp_number=None)
    assert forecast.forecast(session, settings).model is None
    old = {**PARAMS, "window": ["2020-01", "2020-12"]}
    for i, params in enumerate((old, PARAMS), start=1):
        session.add(
            DemandModel(
                id=i,
                model_version="usage_v1",
                params=params,
                source_sha256="0" * 64,
                fitted_at=dt.datetime(2026, 12, 24, tzinfo=dt.UTC),
            )
        )
    session.add(
        Prediction(
            id=1,
            site_id=uuid.uuid4(),
            model_version="usage_v1",
            economics_version="1",
            predicted_p10=1,
            predicted_p50=2,
            predicted_p90=3,
            is_demo=False,
            predicted_at=dt.datetime(2026, 12, 24, tzinfo=dt.UTC),
        )
    )
    session.flush()
    out = forecast.forecast(session, settings)
    assert out.model is not None
    assert out.model.first_month == PARAMS["window"][0]
    assert out.model.suppliers == ["Acme Charge"]
    assert [(p.made, p.checked_against_reality) for p in out.predictions] == [(1, 0)]


def test_the_plan_marks_done_only_from_the_live_system() -> None:
    fresh = forecast.build_plan(whatsapp=False, customer_reports=0, checked=0)
    assert not any(p.done for p in fresh)
    assert {p.when for p in fresh} == {"now", "next", "later"}
    done = [p for p in forecast.build_plan(whatsapp=True, customer_reports=2, checked=5) if p.done]
    assert len(done) == 3


# --- Reports and spend -------------------------------------------------------


def test_reports_are_listed_from_the_stored_payload(session: Session) -> None:
    session.add(
        Report(
            report_id="R1",
            payload={
                "demo": True,
                "site": {"name": "Plot", "line": "Kollam, Kerala"},
                "verdict": {"value": "dont"},
                "breakeven": {"utilisation": 0.05},
                "predicted": {"p10": 0.01, "p50": 0.02, "p90": 0.03},
            },
            economics_version="1",
            model_version="synthetic_v0",
            created_at=dt.datetime(2026, 12, 1, tzinfo=dt.UTC),
        )
    )
    session.flush()
    [row] = outputs.stored_reports(session)
    assert (row.name, row.verdict, row.demo, row.breakeven) == ("Plot", "dont", True, 0.05)
    assert row.pdf_archived is False


def test_spend_adds_up_and_never_shows_a_key(session: Session) -> None:
    for i, cost in enumerate((40, 60), start=1):
        session.add(
            ApiUsageEvent(
                id=i,
                provider="google_maps",
                operation="geocode",
                units_in=1,
                cost_paise=cost,
                price_card_version="v",
                billing_month=dt.date(2026, 12, 1),
                status="ok",
                occurred_at=dt.datetime(2026, 12, 2, tzinfo=dt.UTC),
            )
        )
    session.flush()
    settings = Settings(
        google_maps={"api_key": "SECRET", "monthly_cap": 10, "console_cap_confirmed": True}  # type: ignore[arg-type]
    )
    out = outputs.spend(session, settings)
    assert [(r.calls, r.cost_paise) for r in out.rows] == [(2, 100)]
    assert next(p for p in out.providers if p.provider == "google_maps").key_set
    assert "SECRET" not in out.model_dump_json()


# --- The lock ----------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["/explore", "/explore/stations", "/forecast", "/vahan/monthly", "/console/reports", "/spend"],
)
def test_every_new_page_needs_the_login(path: str) -> None:
    from app.config import get_settings
    from app.main import app

    locked = Settings(
        console_auth_disabled=False, console_secret_key="s" * 32, console_password_hash="x"
    )
    app.dependency_overrides[get_settings] = lambda: locked
    try:
        assert TestClient(app).get(f"/api/internal{path}").status_code == 401
    finally:
        app.dependency_overrides.pop(get_settings)
