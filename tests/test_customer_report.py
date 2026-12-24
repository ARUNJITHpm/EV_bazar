"""The two-step customer report: draft writes nothing, publish logs and stores."""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import scripts.customer_report as cr
from app.config import Settings


def _args(**over: Any) -> argparse.Namespace:
    base = dict(
        name="Plot",
        line=None,
        box_kw=60.0,
        guns=None,
        rent=None,
        price=None,
        hardware_lakh=None,
        transformer_m=None,
        has_transformer=False,
    )
    return argparse.Namespace(**{**base, **over})


SITE: Any = SimpleNamespace(lat=8.5, lng=76.9, data_tier=2)
DISTRICT: Any = SimpleNamespace(name="Kollam", lgd_district_code=1)
STATE: Any = SimpleNamespace(name="KERALA", lgd_state_code=32)


def test_one_box_is_priced_once_whatever_its_guns() -> None:
    two = cr.build_spec(_args(), SITE, DISTRICT, STATE)
    one = cr.build_spec(_args(guns=1), SITE, DISTRICT, STATE)
    assert (two.boxes, two.box_kw, two.connectors) == (1, 60.0, 2)
    assert two.capex.hardware_paise == one.capex.hardware_paise == 60_000_000
    assert two.hardware_words == "1 × 60 kW, 2 guns each"
    assert two.demo is False and two.cpo_options == ()
    assert two.line == "Kollam, Kerala"


def test_stated_costs_replace_the_defaults() -> None:
    s = cr.build_spec(
        _args(
            box_kw=30.0,
            rent=0.0,
            price=20.5,
            hardware_lakh=4.2,
            transformer_m=50,
            has_transformer=True,
        ),
        SITE,
        DISTRICT,
        STATE,
    )
    assert s.connectors == 1
    assert s.rent_paise_per_month == 0
    assert s.selling_paise_per_kwh == 2050
    assert s.capex.hardware_paise == 42_000_000
    assert s.capex.transformer_paise == 0
    assert s.capex.discom_connection_paise == cr.DISCOM_CONNECTION_PAISE + 50 * cr.CABLE_PAISE_PER_M


def test_report_ids_cannot_be_guessed() -> None:
    ids = {cr.new_report_id(32) for _ in range(200)}
    assert len(ids) == 200
    assert all(len(i.split("-")[1]) == 24 for i in ids)


def test_a_demo_payload_cannot_be_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cr, "SessionLocal", lambda: pytest.fail("must not touch the database"))
    monkeypatch.setattr(
        cr.ReportPayload, "model_validate", staticmethod(lambda _: SimpleNamespace(demo=True))
    )
    f = tmp_path / "r.json"
    f.write_text(json.dumps({"payload": {}}), encoding="utf-8")
    assert cr.publish(argparse.Namespace(file=f)) == 1
    assert "demo" in capsys.readouterr().out


def test_a_busy_map_server_is_asked_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cr.time, "sleep", lambda s: None)
    calls = iter([ValueError(), ValueError(), "ok"])

    def flaky() -> str:
        r = next(calls)
        if isinstance(r, Exception):
            raise r
        return r

    assert cr._fetch("roads", flaky) == "ok"

    def down() -> str:
        raise ValueError

    assert cr._fetch("roads", down) is None


@pytest.mark.parametrize(
    ("raw", "kept"), [("+91 98123 45678", "919812345678"), ("", None), (None, None)]
)
def test_the_whatsapp_number_is_kept_as_digits(raw: str | None, kept: str | None) -> None:
    assert Settings(whatsapp_number=raw).whatsapp_number == kept


def test_a_number_without_its_country_code_is_refused() -> None:
    with pytest.raises(ValueError, match="country code"):
        Settings(whatsapp_number="98123")


def _saved(kva: float | None, metres: float | None) -> Any:
    return SimpleNamespace(
        transformer_kva=kva,
        transformer_distance_m=metres,
        answered_at=dt.datetime(2026, 12, 25, tzinfo=dt.UTC),
    )


def test_a_visitors_answers_are_shown_but_never_change_a_paid_report() -> None:
    args = _args()
    said = cr.to_confirm(args, _saved(250.0, 120.0))
    assert "--transformer-m 120" in said[0] and "--has-transformer" in said[1]
    assert all("25 Dec 2026" in line for line in said)
    assert args == _args()
    # 60 kW needs about 47 kVA at managed peak.
    (small,) = cr.to_confirm(args, _saved(25.0, None))
    assert "too small" in small and "--has-transformer" not in small


def test_nothing_to_confirm_once_the_flags_are_given() -> None:
    args = _args(transformer_m=30.0, has_transformer=True)
    assert cr.to_confirm(args, _saved(25.0, 400.0)) == []
    assert cr.to_confirm(_args(), None) == []
