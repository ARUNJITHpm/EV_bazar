"""The /assess teaser - PLAN G.2's front door. PURE.

Breakeven utilisation from arithmetic alone: what share of rated capacity
this site must sell to cover its fixed costs at the assumed price. No model
is consulted, so nothing here is a prediction - which is exactly why the
teaser can exist before the poller has recorded a single row, and why it
writes no ``predictions`` row (rule 5 governs model outputs; there is none).

Every number the customer did not supply is the v0 archetype default - the
same figures the demo report's ledger declares as "archetype default" - and
each tap echoes back what it changed, so the teaser shows its work the way
the report does.

The customer-facing taps are the design flow's four (design/flow-images):
how much space, whether a transformer is near and how big, how far it is, and
what the site is for. Two breakevens come back, always together: the sales that
cover the running costs, and the sales that also pay back the build. The first
alone reads far too kindly to someone with no rent to pay. SPACE moves both.
The transformer answers move CAPEX, so they move only the second, and their
echo says so. The wiring numbers are signed off in design/DECISIONS.md
("Task 3 - the design inputs, wired for real").

Money only from ``compute_roi`` (AGENTS.md rule 1): this module builds the
engine's inputs and reads its outputs, nothing more.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from app.domain.roi.engine import (
    MANAGED_PEAK_FACTOR,
    Capex,
    ChargerSpec,
    RoiInputs,
    RoiResult,
    SiteOpex,
    TariffTerms,
    compute_roi,
    max_kwh_year,
)
from app.models.tariffs import ElectricityTariff

#: PLAN 3.2's power factor; the same constant assemble.py uses.
POWER_FACTOR = 0.9

#: The v0 archetype defaults - identical to the demo report's spec, because
#: the demo's ledger already calls these "archetype default" and two surfaces
#: quoting two different defaults for the same pin would be indefensible.
RATED_KW_EACH = 60.0
SELLING_PAISE_PER_KWH = 2200
RENT_PAISE_PER_MONTH = 4_000_000

#: Capex line items that do not scale with the connector count. Hardware is
#: not here: it scales, at PER_CONNECTOR_HARDWARE_PAISE below.
CIVIL_PAISE = 30_000_000
NEW_TRANSFORMER_PAISE = 20_000_000
DISCOM_CONNECTION_PAISE = 10_000_000
SIGNAGE_CANOPY_PAISE = 2_000_000

#: Up to this load a connection is normally low tension. Above it the site
#: needs a high-tension supply, which has its own tariff.
LOW_TENSION_MAX_KVA = 100.0

#: ---- The signed-off wiring numbers (design/DECISIONS.md, Task 3) ----------
#: Hardware per connector. The v0 archetype was ₹12.0 L of hardware for two
#: 60 kW connectors; ₹6.0 L each is that same figure made to scale rather than
#: fixed, so the default two-connector site is byte-identical to before.
PER_CONNECTOR_HARDWARE_PAISE = 60_000_000
#: Connectors per "how much space" tier. More plugs is the one design input
#: that lowers the running-cost breakeven: the fixed costs (demand charge, rent) spread over a
#: larger ceiling.
CONNECTORS_BY_SPACE = {"small": 2, "medium": 4, "large": 6}
DEFAULT_CONNECTORS = 2
#: LT cabling + trenching from the transformer to the site, per metre. Feeds
#: the connection cost, so it moves the breakeven that repays the build.
CABLE_PAISE_PER_M = 200_000  # ₹2,000/m


@dataclass(frozen=True)
class Taps:
    """The customer taps, every one optional. ``None`` means the tap was
    left unanswered and the archetype default applies - shown as such, never
    silently.

    ``space``, ``transformer_kva`` and ``transformer_distance_m`` are the
    design flow's inputs. The rest are engine levers the current flow does not
    surface but the arithmetic still honours if a caller supplies them (they
    default to the archetype), so the teaser stays general."""

    #: "small" | "medium" | "large" - how much space, driving the connector
    #: count. The one tap that moves breakeven.
    space: str | None = None
    #: An existing transformer's nameplate kVA. At or above the station's
    #: managed-peak kVA it covers the load and the new-transformer cost drops.
    transformer_kva: float | None = None
    #: Metres from that transformer to the site - the cabling run to price.
    transformer_distance_m: float | None = None
    #: What the owner wants the site to do (income / fleet / visitors). It
    #: changes which operators suit the site - the matching half of the
    #: product - and none of this arithmetic; the echo says exactly that.
    intent: str | None = None

    #: Latent engine levers, not asked by the design flow (archetype default
    #: applies). Kept so the pure engine stays fully addressable.
    existing_connection: bool | None = None
    sanctioned_kva: float | None = None
    transformer_on_site: bool | None = None
    land_owned: bool | None = None


@dataclass(frozen=True)
class TapEcho:
    """One tap, echoed back: what was (or was not) provided, and what it did
    to the arithmetic. The honesty firewall in miniature - an input that
    changed nothing must say so."""

    label: str
    provided: bool
    effect: str


#: The prices (Rs 14 to Rs 30 a unit) and monthly rents (nil to Rs 1 lakh) the
#: customer can try on the result screen. Both contain the default above, so the
#: table always holds the headline number itself.
WHAT_IF_PRICES_PAISE = tuple(range(1400, 3001, 100))
WHAT_IF_RENTS_PAISE = tuple(range(0, 10_000_001, 1_000_000))
#: Shown where a tariff row carries no electricity duty: what 10% would do.
#: An illustration of the size of the gap, not a claim that 10% is payable.
DUTY_ILLUSTRATION = 0.10
#: How the build is paid back: over ten years, at 12% a year. The full report
#: uses the same two figures.
HORIZON_YEARS = 10
DISCOUNT_PCT = 0.12


@dataclass(frozen=True)
class WhatIf:
    """Breakeven kWh a day at every price and rent on offer, worked out here so
    the browser only looks a figure up (AGENTS.md rule 1: money comes from the
    engine). ``kwh_day[r][p]`` is rent ``r`` at price ``p``; None = no volume
    breaks even at that price. ``full_cost_kwh_day`` is the same table with the
    build cost paid back as well."""

    prices_paise: tuple[int, ...]
    rents_paise: tuple[int, ...]
    kwh_day: tuple[tuple[float | None, ...], ...]
    full_cost_kwh_day: tuple[tuple[float | None, ...], ...]
    #: What the station could deliver flat out, to turn a figure into a share.
    max_kwh_day: float


@dataclass(frozen=True)
class TeaserResult:
    """The certain number and everything needed to defend it. ``utilisation``
    is None when the margin is negative at the assumed price - a real answer
    ("no utilisation breaks even"), not an error."""

    utilisation: float | None
    kwh_year: float | None
    kwh_day: float | None
    #: The same bar with the build cost paid back over ``HORIZON_YEARS``.
    full_cost_utilisation: float | None
    full_cost_kwh_day: float | None
    build_cost_paise: int
    connectors: int
    rated_kw_each: float
    selling_paise_per_kwh: int
    sanctioned_kva: float
    energy_tariff_paise_per_kwh: int
    rent_paise_per_month: int
    #: Breakeven with ``DUTY_ILLUSTRATION`` added; None once a duty is on file.
    duty_kwh_day: float | None
    duty_full_cost_kwh_day: float | None
    what_if: WhatIf
    #: Provenance, straight off the tariff row: a breakeven number that cannot
    #: name its SERC order is not defensible to a customer whose bill disagrees.
    tariff_source: str
    taps: tuple[TapEcho, ...]
    notes: tuple[str, ...]


def priced_kva(taps: Taps) -> float:
    """The connection size this site is priced at. It also decides whether the
    low- or the high-tension tariff applies, so the caller needs it BEFORE it
    picks the row."""
    if taps.sanctioned_kva is not None:
        return taps.sanctioned_kva
    # Rounded as the engine rounds its managed-peak option.
    return round(_connectors(taps) * RATED_KW_EACH / POWER_FACTOR * MANAGED_PEAK_FACTOR, 1)


def _connectors(taps: Taps) -> int:
    if taps.space is None:
        return DEFAULT_CONNECTORS
    return CONNECTORS_BY_SPACE.get(taps.space, DEFAULT_CONNECTORS)


def _capex(taps: Taps, connectors: int, managed_peak_kva: float) -> Capex:
    """Build cost for this site. Hardware scales with the plug count; the
    transformer and cabling lines follow the customer's transformer answers."""
    hardware = connectors * PER_CONNECTOR_HARDWARE_PAISE

    # An existing transformer covers the load if its nameplate meets the
    # station's managed-peak kVA; then no new transformer is built. (The
    # latent transformer_on_site lever still forces it to zero if set.)
    covered = taps.transformer_on_site is True or (
        taps.transformer_kva is not None and taps.transformer_kva >= managed_peak_kva
    )
    transformer = 0 if covered else NEW_TRANSFORMER_PAISE

    discom = 0 if taps.existing_connection else DISCOM_CONNECTION_PAISE
    cabling = round((taps.transformer_distance_m or 0.0) * CABLE_PAISE_PER_M)

    return Capex(
        hardware_paise=hardware,
        civil_paise=CIVIL_PAISE,
        transformer_paise=transformer,
        discom_connection_paise=discom + cabling,
        signage_canopy_paise=SIGNAGE_CANOPY_PAISE,
    )


def _run(
    tariff: TariffTerms,
    kva: float,
    capex: Capex,
    rent_paise_month: int,
    connectors: int,
    selling_paise: int = SELLING_PAISE_PER_KWH,
) -> RoiResult:
    chargers = (ChargerSpec(kw=RATED_KW_EACH, count=connectors),)
    return compute_roi(
        RoiInputs(
            chargers=chargers,
            tariff=tariff,
            capex=capex,
            opex=SiteOpex(sanctioned_kva=kva, rent_paise_per_month=rent_paise_month),
            selling_paise_per_kwh=selling_paise,
            # Breakeven does not read the ramp, but the engine (rightly)
            # refuses an empty one - one nominal year satisfies it.
            kwh_by_year=(max_kwh_year(chargers) * 0.15,),
            horizon_years=HORIZON_YEARS,
            discount_pct=DISCOUNT_PCT,
        )
    )


def _per_day(kwh_year: float | None) -> float | None:
    return None if kwh_year is None else kwh_year / 365.0


def _lakh(paise: float) -> str:
    return f"₹{paise / 10_000_000:.1f} L"


def _echoes(
    taps: Taps, connectors: int, managed_peak_kva: float, cabling_paise: int
) -> tuple[TapEcho, ...]:
    # SPACE - the one that moves both figures.
    if taps.space is None:
        space_fx = f"not provided - {DEFAULT_CONNECTORS} chargers assumed, our standard size"
    else:
        tier = {
            "small": "a couple of car parks",
            "medium": "a corner of a plot or yard",
            "large": "an open site",
        }.get(taps.space, "the space given")
        space_fx = f"{tier} - {connectors} chargers; " + (
            "that is our standard size, so neither figure moved"
            if connectors == DEFAULT_CONNECTORS
            else "more chargers cost more to build and spread the fixed costs over more "
            "capacity, which is why both figures moved"
        )

    # TRANSFORMER near + how big -> whether a new one is built (capex).
    if taps.transformer_kva is None:
        tx_fx = (
            f"not provided - we added a new transformer ({_lakh(NEW_TRANSFORMER_PAISE)}) to the "
            "build cost"
        )
    elif taps.transformer_kva >= managed_peak_kva:
        tx_fx = (
            f"{taps.transformer_kva:.0f} kVA is big enough for the ~{managed_peak_kva:.0f} kVA "
            f"these chargers need, so we left out a new transformer "
            f"({_lakh(NEW_TRANSFORMER_PAISE)}). That holds only if your electricity company "
            "confirms it has spare capacity. It lowers the build cost, not the running costs"
        )
    else:
        tx_fx = (
            f"{taps.transformer_kva:.0f} kVA is less than the ~{managed_peak_kva:.0f} kVA these "
            f"chargers need, so a new transformer ({_lakh(NEW_TRANSFORMER_PAISE)}) stays in the "
            "build cost"
        )

    # DISTANCE -> the cabling run (capex).
    if taps.transformer_distance_m is None:
        dist_fx = "not provided - no cable is in the build cost yet; the site survey sets it"
    else:
        dist_fx = (
            f"{taps.transformer_distance_m:.0f} m of cable at ₹2,000 a metre adds "
            f"{_lakh(cabling_paise)} to the build cost, not the running costs"
        )

    # INTENT -> operator match, never arithmetic.
    if taps.intent is not None:
        intent_fx = (
            f"noted ({taps.intent}) - it changes which operators suit the site, not this arithmetic"
        )
    else:
        intent_fx = "not provided - it would change the operator match, not this arithmetic"

    return (
        TapEcho("How much space is there?", taps.space is not None, space_fx),
        TapEcho("Transformer near the site?", taps.transformer_kva is not None, tx_fx),
        TapEcho("How far is the transformer?", taps.transformer_distance_m is not None, dist_fx),
        TapEcho("What should this site do?", taps.intent is not None, intent_fx),
    )


def compute_teaser(tariff_row: ElectricityTariff, taps: Taps) -> TeaserResult:
    """The teaser for one pin, given the EV tariff row governing its state.

    Pure: the caller looks the row up (``state_ev_tariff``) and decides what
    "today" means; this function only does arithmetic on what it is handed.
    """
    tariff = TariffTerms(
        energy_paise_per_kwh=tariff_row.energy_paise_per_kwh,
        demand_paise_per_kva_month=tariff_row.demand_paise_per_kva_month,
        fixed_paise_per_month=tariff_row.fixed_paise_per_month,
        duty_pct=tariff_row.duty_bp / 10_000,
    )

    connectors = _connectors(taps)
    full_kva = connectors * RATED_KW_EACH / POWER_FACTOR
    managed_peak_kva = full_kva * MANAGED_PEAK_FACTOR

    capex = _capex(taps, connectors, managed_peak_kva)
    cabling_paise = round((taps.transformer_distance_m or 0.0) * CABLE_PAISE_PER_M)
    rent = 0 if taps.land_owned else RENT_PAISE_PER_MONTH

    # Same discipline as assemble.py: when the customer has not named a
    # sanctioned load, price the kVA we would actually advise (managed peak).
    kva = priced_kva(taps)
    run = _run(tariff, kva, capex, rent, connectors)

    table = [
        [_run(tariff, kva, capex, r, connectors, p) for p in WHAT_IF_PRICES_PAISE]
        for r in WHAT_IF_RENTS_PAISE
    ]
    what_if = WhatIf(
        prices_paise=WHAT_IF_PRICES_PAISE,
        rents_paise=WHAT_IF_RENTS_PAISE,
        kwh_day=tuple(tuple(_per_day(c.breakeven_kwh_year) for c in row) for row in table),
        full_cost_kwh_day=tuple(
            tuple(_per_day(c.full_cost_breakeven_kwh_year) for c in row) for row in table
        ),
        max_kwh_day=run.max_kwh_year / 365.0,
    )
    duty_kwh_day = duty_full_cost_kwh_day = None
    if not tariff_row.duty_bp:
        with_duty = _run(replace(tariff, duty_pct=DUTY_ILLUSTRATION), kva, capex, rent, connectors)
        duty_kwh_day = _per_day(with_duty.breakeven_kwh_year)
        duty_full_cost_kwh_day = _per_day(with_duty.full_cost_breakeven_kwh_year)

    notes = [
        "The selling price, rent, maintenance and build cost are our standard assumptions for "
        "a roadside city site, not quotations. The full report lists every one.",
        "This is arithmetic, not a prediction. How much a charger here is likely to sell is "
        "the full report's question, answered as a low, middle and high figure.",
    ]
    # ``state_ev_tariff`` falls back to the other kind when the right one is not
    # on file; a customer has to be told whose rate they are looking at.
    needs = "LT" if kva <= LOW_TENSION_MAX_KVA else "HT"
    names = {"LT": "low-tension", "HT": "high-tension"}
    held = tariff_row.consumer_category[:2]
    if held in names and held != needs:
        notes.append(
            f"A connection of about {kva:.0f} kVA normally pays the {names[needs]} rate. We do "
            f"not have that rate for this state yet, so these figures use the {names[held]} one."
        )
    if run.breakeven_utilisation is None:
        # The engine's own reason, repeated verbatim - never paraphrased into
        # something softer.
        notes.extend(a for a in run.assumptions if "no utilisation breaks even" in a)

    return TeaserResult(
        utilisation=run.breakeven_utilisation,
        kwh_year=run.breakeven_kwh_year,
        kwh_day=_per_day(run.breakeven_kwh_year),
        full_cost_utilisation=run.full_cost_breakeven_utilisation,
        full_cost_kwh_day=_per_day(run.full_cost_breakeven_kwh_year),
        build_cost_paise=capex.net_paise,
        connectors=connectors,
        rated_kw_each=RATED_KW_EACH,
        selling_paise_per_kwh=SELLING_PAISE_PER_KWH,
        sanctioned_kva=kva,
        energy_tariff_paise_per_kwh=tariff_row.energy_paise_per_kwh,
        rent_paise_per_month=rent,
        duty_kwh_day=duty_kwh_day,
        duty_full_cost_kwh_day=duty_full_cost_kwh_day,
        what_if=what_if,
        tariff_source=f"{tariff_row.discom or 'SERC'} · {tariff_row.order_number}",
        taps=_echoes(taps, connectors, managed_peak_kva, cabling_paise),
        notes=tuple(notes),
    )
