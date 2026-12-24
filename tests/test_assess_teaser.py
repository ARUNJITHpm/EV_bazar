"""The /assess teaser - PLAN G.2's arithmetic, pure and pinned.

``compute_teaser`` takes a tariff row and the design flow's taps and returns
the one certain number. The properties worth pinning are the honesty rules:
the SPACE tap moves breakeven in the right DIRECTION (more plugs spread fixed
costs, so the bar drops), the transformer taps move only the breakeven that
repays the build, an unanswered tap is echoed as not provided, and a
negative margin comes back as "no utilisation breaks even" with the engine's
own reason - never as an exception or a softened story.
"""

from __future__ import annotations

import datetime as dt

from app.domain.report.teaser import (
    DEFAULT_CONNECTORS,
    RENT_PAISE_PER_MONTH,
    SELLING_PAISE_PER_KWH,
    Taps,
    compute_teaser,
    priced_kva,
)
from app.models.tariffs import ElectricityTariff


def _tariff(energy_paise: int = 640) -> ElectricityTariff:
    # A row shaped like the seeded KSERC order; no database needed - the
    # function is pure over the row object.
    return ElectricityTariff(
        lgd_state_code=32,
        discom="KSEB",
        consumer_category="LT EV charging",
        ev_specific=True,
        energy_paise_per_kwh=energy_paise,
        demand_paise_per_kva_month=40_000,
        fixed_paise_per_month=0,
        duty_bp=0,
        effective_from=dt.date(2024, 4, 1),
        order_number="OA-XX/2024",
        source_pdf="kserc_order.pdf",
    )


def test_defaults_produce_a_defensible_breakeven() -> None:
    t = compute_teaser(_tariff(), Taps())
    assert t.utilisation is not None and 0 < t.utilisation < 0.5
    assert t.kwh_day is not None and t.kwh_day > 0
    # The archetype default is a two-connector site.
    assert t.connectors == DEFAULT_CONNECTORS
    # Provenance must survive to the customer: the SERC order, by name.
    assert "OA-XX/2024" in t.tariff_source
    # All four taps unanswered - every echo must say so.
    assert all(not tap.provided for tap in t.taps)
    assert all("not provided" in tap.effect for tap in t.taps)


def test_more_space_means_more_plugs_and_a_lower_breakeven() -> None:
    base = compute_teaser(_tariff(), Taps())
    big = compute_teaser(_tariff(), Taps(space="large"))
    assert base.utilisation is not None and big.utilisation is not None
    # An open site is six connectors, not two.
    assert big.connectors == 6 and base.connectors == DEFAULT_CONNECTORS
    # More plugs spread the fixed costs (demand charge, rent) over a larger
    # ceiling, so the bar drops - never rises.
    assert big.utilisation < base.utilisation
    # And the echo must own the fact that this is the tap that moved it.
    echo = next(tap for tap in big.taps if tap.label == "How much space is there?")
    assert echo.provided
    assert "moved" in echo.effect


def test_transformer_answers_move_capex_not_breakeven() -> None:
    base = compute_teaser(_tariff(), Taps())
    # A big transformer on hand (covers the ~93 kVA managed peak) and a 200 m
    # cabling run: both are capex, which breakeven does not read.
    wired = compute_teaser(_tariff(), Taps(transformer_kva=250.0, transformer_distance_m=200.0))
    assert wired.utilisation == base.utilisation
    # 2.0 L of transformer out, 4.0 L of cable in: the build costs 2.0 L more,
    # and the bar that repays it has to rise with it.
    assert wired.build_cost_paise - base.build_cost_paise == 20_000_000
    assert wired.full_cost_kwh_day is not None and base.full_cost_kwh_day is not None
    assert wired.full_cost_kwh_day > base.full_cost_kwh_day

    tx = next(tap for tap in wired.taps if tap.label == "Transformer near the site?")
    assert tx.provided
    assert "left out a new transformer" in tx.effect and "spare capacity" in tx.effect

    dist = next(tap for tap in wired.taps if tap.label == "How far is the transformer?")
    assert dist.provided
    assert "build cost, not the running costs" in dist.effect


def test_a_small_transformer_still_needs_a_new_one() -> None:
    # 40 kVA is under the two-connector station's ~93 kVA managed peak, so a
    # new transformer stays in capex - the echo must not claim the cost dropped.
    t = compute_teaser(_tariff(), Taps(transformer_kva=40.0))
    tx = next(tap for tap in t.taps if tap.label == "Transformer near the site?")
    assert tx.provided
    assert "new transformer" in tx.effect and "stays in the build cost" in tx.effect


def test_intent_is_noted_but_admits_it_moves_no_arithmetic() -> None:
    base = compute_teaser(_tariff(), Taps())
    with_intent = compute_teaser(_tariff(), Taps(intent="income"))
    # Intent feeds the operator match, never the arithmetic - the number must
    # not move, and the echo must own that rather than implying influence.
    assert with_intent.utilisation == base.utilisation
    echo = next(tap for tap in with_intent.taps if tap.label == "What should this site do?")
    assert echo.provided
    assert "not this arithmetic" in echo.effect


def test_negative_margin_is_an_answer_not_an_error() -> None:
    # An energy tariff above the selling price: nothing breaks even, and the
    # teaser says so with the engine's own words rather than raising.
    t = compute_teaser(_tariff(energy_paise=3_000), Taps())
    assert t.utilisation is None
    assert t.kwh_year is None and t.kwh_day is None
    assert any("no utilisation breaks even" in note for note in t.notes)


def test_the_connection_size_is_known_before_the_tariff_is_picked() -> None:
    for space in (None, "small", "medium", "large"):
        taps = Taps(space=space)
        assert priced_kva(taps) == compute_teaser(_tariff(), taps).sanctioned_kva


def test_the_what_if_table_agrees_with_the_headline() -> None:
    t = compute_teaser(_tariff(), Taps())
    w = t.what_if
    rent = w.rents_paise.index(RENT_PAISE_PER_MONTH)
    price = w.prices_paise.index(SELLING_PAISE_PER_KWH)
    assert w.kwh_day[rent][price] == t.kwh_day
    assert w.full_cost_kwh_day[rent][price] == t.full_cost_kwh_day
    assert t.kwh_day is not None and t.utilisation is not None
    assert abs(t.kwh_day / w.max_kwh_day - t.utilisation) < 1e-9


def test_less_rent_and_a_higher_price_both_lower_the_bar() -> None:
    w = compute_teaser(_tariff(), Taps()).what_if
    by_rent = [row[-1] for row in w.kwh_day]
    by_price = [v for v in w.kwh_day[0] if v is not None]
    assert by_rent == sorted(by_rent) and by_rent[0] < by_rent[-1]  # type: ignore[type-var, operator]
    assert by_price == sorted(by_price, reverse=True)


def test_a_price_below_cost_has_no_breakeven_in_the_table() -> None:
    w = compute_teaser(_tariff(energy_paise=2_000), Taps()).what_if
    assert w.kwh_day[0][0] is None
    assert w.kwh_day[0][-1] is not None


def test_a_rent_free_site_is_still_told_what_the_build_needs() -> None:
    # The Kerala low-tension rate, worked by hand: 18.2 L over ten years at 12%
    # is 3.221 L a year, maintenance is 0.72 L, a unit leaves Rs 14.454.
    row = _tariff(energy_paise=715)
    row.demand_paise_per_kva_month = 0
    t = compute_teaser(row, Taps(space="small"))
    price = t.what_if.prices_paise.index(SELLING_PAISE_PER_KWH)
    running, full = t.what_if.kwh_day[0][price], t.what_if.full_cost_kwh_day[0][price]
    assert t.build_cost_paise == 182_000_000
    assert running is not None and full is not None
    assert abs(running - 72_000 / 14.454 / 365) < 0.1
    assert abs(full - (72_000 + 322_111) / 14.454 / 365) < 0.1


def test_the_customer_is_told_when_the_right_tariff_is_missing() -> None:
    row = _tariff()  # low-tension
    assert not any("high-tension" in n for n in compute_teaser(row, Taps(space="small")).notes)
    assert any("high-tension" in n for n in compute_teaser(row, Taps(space="large")).notes)
    row.consumer_category = "HT EV"
    assert not any("low-tension" in n for n in compute_teaser(row, Taps(space="large")).notes)
    assert any("low-tension" in n for n in compute_teaser(row, Taps(space="small")).notes)


def test_missing_duty_is_shown_until_a_duty_is_on_file() -> None:
    row = _tariff()
    without = compute_teaser(row, Taps())
    assert without.duty_kwh_day is not None and without.kwh_day is not None
    assert without.duty_kwh_day > without.kwh_day
    row.duty_bp = 1_000
    on_file = compute_teaser(row, Taps())
    assert on_file.duty_kwh_day is None and on_file.duty_full_cost_kwh_day is None
    assert on_file.full_cost_kwh_day == without.duty_full_cost_kwh_day
    assert on_file.kwh_day == without.duty_kwh_day


def test_the_standard_size_is_not_said_to_have_moved_the_figure() -> None:
    small = compute_teaser(_tariff(), Taps(space="small"))
    assert small.utilisation == compute_teaser(_tariff(), Taps()).utilisation
    assert "neither figure moved" in small.taps[0].effect


def test_the_notes_carry_no_internal_words() -> None:
    notes = " ".join(compute_teaser(_tariff(), Taps()).notes)
    assert not any(word in notes for word in ("archetype", "P10", "ledger", "_"))
