"""Roaming visibility, plan Steps 0-2 and 4: the app registry, the matcher, the labels.

Pinned: every app is off until a person records its terms; a shared EVSE id
is authoritative; a different named network is never ours however close; a
relabelling app can only reach "probable"; an unplaceable operator name goes
to review; missing data never counts as agreement; one miss is a blip and two
are a removal; a failed sweep is never "not listed"; and the newest tie-up row
for a charger overrides the network-wide one.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.domain.roaming import apps
from app.domain.roaming.apps import AppNotAuthorisedError, authorised_apps, get_app
from app.domain.roaming.changes import Agreement, Sighting, fold, tie_up_on
from app.domain.roaming.match import (
    AppView,
    Listing,
    Plug,
    Target,
    distance_m,
    names_match,
    normalise_evse,
    plugs_match,
    verdict,
)
from app.models.base import Base
from app.models.roaming import RoamingAgreement, RoamingSighting, RoamingSweep, RoamingTarget

# --- Step 0: the registry ---------------------------------------------------------


def test_every_app_is_off_until_a_person_switches_it_on() -> None:
    assert authorised_apps() == []
    with pytest.raises(AppNotAuthorisedError, match="switched off"):
        get_app("goec").check()


def test_switching_on_needs_the_terms_written_down() -> None:
    goec = get_app("goec")
    with pytest.raises(AppNotAuthorisedError, match="terms"):
        dataclasses.replace(goec, authorised=True, terms_url=None, terms_note=None).check()
    dataclasses.replace(
        goec, authorised=True, terms_url="https://goec.example/terms", terms_note="ok"
    ).check()
    nothing = dataclasses.replace(get_app("statiq"), authorised=True, terms_url="u", terms_note="n")
    with pytest.raises(AppNotAuthorisedError, match="nothing reads"):
        nothing.check()


def test_apps_whose_terms_forbid_collection_stay_off() -> None:
    """Read 2026-12-21: recording terms that forbid it is not permission."""
    for key in ("goec", "zeon", "statiq", "jio_bp"):
        app = get_app(key)
        assert app.terms_note and app.terms_note.startswith("FORBIDS"), key
        assert not app.authorised, key


def test_the_registry_reads_only_feeds_the_inventory_job_already_stores() -> None:
    inventory = {"open_charge_map", "goec", "zeon", "pulse", "tata_power"}
    for app in apps.APPS:
        if app.read_via == "inventory":
            assert app.inventory_source in inventory, app.key
    assert "google_maps" not in apps.BY_KEY  # its terms forbid storing results
    with pytest.raises(AppNotAuthorisedError, match="not in the registry"):
        get_app("google_maps")


# --- Step 2: the matcher -------------------------------------------------------------

LAT, LNG = 9.9817, 76.2755  # Kochi
CCS60x2 = (Plug("CCS2", 60.0, 2),)
GOEC = AppView(company="GO EC", relabels=True)
PULSE = AppView(company="Pulse Energy", relabels=False)


def north(metres: float) -> float:
    return LAT + metres / 111_195


def target(**over: object) -> Target:
    base: dict[str, object] = {
        "id": 1,
        "name": "Marine Drive Hub",
        "lat": LAT,
        "lng": LNG,
        "operator": "chargeMOD",
        "evse_ids": ("IN*CMD*E1",),
        "plugs": CCS60x2,
    }
    base.update(over)
    return Target(**base)  # type: ignore[arg-type]


def listing(key: str = "L1", metres: float = 10, **over: object) -> Listing:
    base: dict[str, object] = {
        "key": key,
        "name": "Somewhere Else",
        "lat": north(metres),
        "lng": LNG,
        "operator_raw": "ChargeMOD",
        "evse_ids": (),
        "plugs": CCS60x2,
    }
    base.update(over)
    return Listing(**base)  # type: ignore[arg-type]


def test_distance_is_in_metres() -> None:
    assert distance_m(LAT, LNG, north(30), LNG) == pytest.approx(30, abs=0.1)


def test_a_shared_evse_id_wins_however_far_and_whoever_it_names() -> None:
    far = listing(metres=5_000, operator_raw="Zeon", evse_ids=("in-cmd-e1",))
    v = verdict(target(), [far], PULSE)
    assert v.outcome == "seen" and v.best is not None and v.best.level == "exact"
    assert normalise_evse("IN*CMD*E1") == normalise_evse("in-cmd-e1") == "INCMDE1"


def test_our_network_named_close_by_with_the_same_plugs_is_strong() -> None:
    v = verdict(target(evse_ids=()), [listing(operator_raw="ChargeMod (IN)")], PULSE)
    assert v.best is not None and v.best.level == "strong"


def test_a_relabelling_app_can_only_reach_probable() -> None:
    v = verdict(
        target(evse_ids=()),
        [listing(operator_raw="GO EC", plugs=(Plug(None, 60.0, 1), Plug(None, 60.0, 1)))],
        GOEC,
    )
    assert v.outcome == "seen" and v.best is not None and v.best.level == "probable"


def test_a_different_named_network_is_never_ours_however_close() -> None:
    v = verdict(target(evse_ids=()), [listing(metres=3, operator_raw="Zeon")], GOEC)
    assert (v.outcome, v.best) == ("not_seen", None)


def test_an_operator_nobody_can_place_goes_to_review() -> None:
    v = verdict(target(evse_ids=()), [listing(operator_raw="HPCL eCharge")], PULSE)
    assert v.outcome == "needs_review"
    assert v.best is not None and "HPCL" in v.best.why


def test_the_same_name_is_probable_within_100_m_or_250_m_when_it_names_us() -> None:
    t = target(evse_ids=())
    near = listing(metres=80, name="Marine Drive EV Charging Hub", plugs=(), operator_raw=None)
    assert verdict(t, [near], PULSE).best.level == "probable"  # type: ignore[union-attr]
    # Feeds put the same charger up to ~180 m apart: our name AND our network reach 250 m.
    named = listing(metres=150, name="chargeMOD | Marine Drive Hub", plugs=())
    assert verdict(t, [named], PULSE).best.level == "probable"  # type: ignore[union-attr]
    silent = dataclasses.replace(named, operator_raw=None)
    assert verdict(t, [silent], PULSE).outcome == "not_seen"
    assert verdict(t, [listing(metres=300, name="Marine Drive Hub")], PULSE).outcome == "not_seen"


def test_same_plugs_and_name_with_our_network_is_strong_out_to_100_m() -> None:
    v = verdict(
        target(evse_ids=()), [listing(metres=87, name="chargeMOD | Marine Drive Hub")], PULSE
    )
    assert v.best is not None and v.best.level == "strong"


def test_network_names_are_dropped_as_whole_phrases() -> None:
    # "Pulse Energy" is the app; the "energy" in "Sihla Energy" is the place's own.
    assert names_match(
        "Sihla Energy EVCS - ChargeMOD",
        "chargeMOD | Sihla Energy | Karuvannur | EVCS",
        ("chargeMOD", "Pulse Energy"),
    )
    assert not names_match("ChargeMOD EVCS", "chargeMOD | Other Place EVCS", ("chargeMOD",))
    assert names_match("EL shaddai EV station", "ELShaddai")


def test_the_best_candidate_wins_and_the_rest_are_kept_for_review() -> None:
    v = verdict(
        target(evse_ids=()),
        [listing("weak", 60, operator_raw="HPCL eCharge"), listing("good", 12)],
        PULSE,
    )
    assert v.best is not None and v.best.listing_key == "good"
    assert [c.listing_key for c in v.others] == ["weak"]


def test_plugs_compare_power_alone_when_either_side_omits_standards() -> None:
    assert plugs_match(CCS60x2, (Plug(None, 60.0), Plug(None, 60.4)))
    assert not plugs_match(CCS60x2, (Plug(None, 60.0),))  # one plug short
    assert not plugs_match(CCS60x2, (Plug("CHAdeMO", 60.0, 2),))  # both named, differ
    assert plugs_match(CCS60x2, (Plug("CCS (Type 2)", 60.0, 2),))


def test_names_need_two_shared_words_or_an_exact_match() -> None:
    assert names_match("Marine Drive Hub", "Marine Drive")
    assert names_match("Lulu", "LULU")
    assert not names_match("Hub", "Mall Hub")  # "hub" is noise: nothing left
    assert not names_match("Marine Drive", "Marine Lines")


def test_missing_data_never_counts_as_agreement() -> None:
    # no plugs on the target: cannot be strong, falls to review
    v = verdict(target(evse_ids=(), plugs=()), [listing()], PULSE)
    assert v.best is not None and v.best.level == "unresolved"
    # a listing with no coordinates can only match by EVSE id
    blind = listing(lat=None, lng=None)
    assert verdict(target(evse_ids=()), [blind], PULSE).outcome == "not_seen"
    assert (
        verdict(target(), [dataclasses.replace(blind, evse_ids=("IN*CMD*E1",))], PULSE).outcome
        == "seen"
    )
    # a plug without a power, or no names at all
    assert not plugs_match((Plug("CCS2", None),), (Plug("CCS2", None),))
    assert not names_match(None, "Marine Drive")
    # a target with no coordinates
    assert (
        verdict(target(lat=None, lng=None, evse_ids=()), [listing()], PULSE).outcome == "not_seen"
    )


# --- Step 4: labels and changes ---------------------------------------------------------

T0 = dt.datetime(2026, 12, 6, 3, tzinfo=dt.UTC)
TODAY = dt.date(2026, 12, 21)


def week(n: int) -> dt.datetime:
    return T0 + dt.timedelta(weeks=n)


def tie(
    target_id: int | None = None,
    starts: str = "2026-11-01",
    ends: str | None = None,
    recorded: int = 0,
) -> Agreement:
    return Agreement(
        "chargemod",
        "goec",
        target_id,
        dt.date.fromisoformat(starts),
        dt.date.fromisoformat(ends) if ends else None,
        T0 + dt.timedelta(days=recorded),
    )


def label(
    sightings: list[Sighting], agreements: list[Agreement] | None = None, app: str = "goec"
) -> tuple[str, object]:
    status, changes = fold(1, app, "chargemod", sightings, agreements or [], TODAY)
    return status.label, (status, changes)


def test_seen_with_a_tie_up_is_listed_and_without_one_is_showing_no_tie_up() -> None:
    seen = [Sighting(week(0), "seen", "strong")]
    assert label(seen, [tie()])[0] == "listed"
    assert label(seen)[0] == "showing_no_tie_up"
    assert label(seen, app="chargemod")[0] == "listed"  # its own app needs no tie-up


def test_one_miss_is_a_blip_two_are_a_removal_and_a_return_is_listed_again() -> None:
    s = [Sighting(week(0), "seen", "strong"), Sighting(week(1), "not_seen")]
    lab, (status, _) = label(s, [tie()])
    assert lab == "listed" and status.missed_last  # type: ignore[attr-defined]
    s.append(Sighting(week(2), "not_seen"))
    lab, (_, changes) = label(s, [tie()])
    assert lab == "removed"
    assert [c.kind for c in changes if c.kind != "tie_up_started"] == ["appeared", "removed"]  # type: ignore[attr-defined]
    s.append(Sighting(week(3), "seen", "probable"))
    lab, (status, changes) = label(s, [tie()])
    assert lab == "listed" and status.level == "probable"  # type: ignore[attr-defined]
    assert changes[-1].kind == "listed_again"  # type: ignore[index]


def test_a_failed_sweep_is_never_a_miss_and_never_not_listed() -> None:
    s = [
        Sighting(week(0), "seen", "strong"),
        Sighting(week(1), "not_checked"),
        Sighting(week(2), "not_seen"),
        Sighting(week(3), "not_checked"),
    ]
    lab, (status, _) = label(s, [tie()])
    assert lab == "not_checked"
    assert status.last_known == "listed"  # type: ignore[attr-defined]  # one real miss only
    assert label([Sighting(week(0), "not_checked")])[0] == "not_checked"
    assert label([])[0] == "not_checked"


def test_never_seen_reads_tie_up_not_showing_or_not_listed() -> None:
    missing = [Sighting(week(0), "not_seen"), Sighting(week(1), "not_seen")]
    assert label(missing, [tie()])[0] == "tie_up_not_showing"
    assert label(missing)[0] == "not_listed"


def test_something_unsettled_nearby_reads_needs_review() -> None:
    assert label([Sighting(week(0), "needs_review", "unresolved")])[0] == "needs_review"


def test_a_charger_row_overrides_the_network_row_and_the_newest_row_wins() -> None:
    network = tie()
    except_this = tie(target_id=1, starts="2026-11-01", ends="2026-11-02", recorded=1)
    assert tie_up_on([network], "chargemod", "goec", 1, TODAY)
    assert not tie_up_on([network, except_this], "chargemod", "goec", 1, TODAY)
    assert tie_up_on([network, except_this], "chargemod", "goec", 2, TODAY)
    ended = tie(ends="2026-12-15", recorded=2)
    assert not tie_up_on([network, ended], "chargemod", "goec", 2, TODAY)
    _, (_, changes) = label([Sighting(week(0), "seen", "strong")], [network, ended])
    assert [c.kind for c in changes] == ["tie_up_started", "appeared", "tie_up_ended"]  # type: ignore[attr-defined]


# --- Step 1: the tables -------------------------------------------------------------------


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    tables = [m.__table__ for m in (RoamingTarget, RoamingAgreement, RoamingSweep, RoamingSighting)]
    Base.metadata.create_all(engine, tables=tables)  # type: ignore[arg-type]
    with Session(engine) as s:
        yield s


def test_the_tables_hold_a_sweep_and_refuse_a_second_sighting_per_sweep(session: Session) -> None:
    t = RoamingTarget(
        name="Marine Drive Hub",
        lat=LAT,
        lng=LNG,
        home_app="chargemod",
        operator="chargeMOD",
        plugs=[{"standard": "CCS2", "power_kw": 60, "quantity": 2}],
    )
    session.add(t)
    session.flush()
    session.add(
        RoamingAgreement(home_app="chargemod", partner_app="goec", starts_on=TODAY, evidence="test")
    )
    sweep = RoamingSweep(app="goec", started_at=T0, outcome="complete", listings=583)
    session.add(sweep)
    session.flush()
    session.add(RoamingSighting(sweep_id=sweep.id, target_id=t.id, result="seen", level="strong"))
    session.commit()
    assert session.scalars(select(RoamingSighting.result)).all() == ["seen"]
    session.add(RoamingSighting(sweep_id=sweep.id, target_id=t.id, result="not_seen"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_the_tables_refuse_nonsense(session: Session) -> None:
    session.add(RoamingTarget(name="x", lat=LAT, lng=LNG, home_app="chargemod", kind="lead"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    session.add(RoamingSweep(app="goec", started_at=T0, outcome="maybe"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    session.add(
        RoamingAgreement(home_app="goec", partner_app="goec", starts_on=TODAY, evidence="test")
    )
    with pytest.raises(IntegrityError):
        session.commit()
