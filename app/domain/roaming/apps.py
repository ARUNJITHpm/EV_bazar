"""The apps a customer's charger might show in - ROAMING_VISIBILITY_PLAN Step 0.

**A code registry, not a table** (the plan said ``roaming_apps``; this follows
``domain/polling/sources.py`` instead): switching an app on must be a reviewable
diff, not a row somebody inserted. Every app starts **off**. To switch one on,
record where its terms are and what they allow, then set ``authorised=True`` -
the registry refuses an authorised app without both.

**How each app is read:**

    inventory   reuse what the weekly station-inventory job already stored in
                ``competitor_stations`` under ``inventory_source`` - no new request
                to anybody
    csv         listings exported by ``evcs_poller`` on the PC or the moto (apps
                that need a login), fed in through ``refresh_stations --csv``
    none        nothing reads it yet

**Relabelling.** Some apps show every charger under their own brand, roamed or
not (GO EC's feed names all 583 of its stations "GO EC"). Others keep the real
network's name (Pulse lists ChargeMOD, ChargeZone and 30 more by name). The
matcher needs to know which, so a co-located charger of a *different* named
network is never mistaken for ours, while a relabelled one still can be.

Google Maps is left out on purpose: its terms forbid storing what it returns.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ReadVia = Literal["inventory", "csv", "none"]
Kind = Literal["cpo_app", "emsp_app", "directory"]


class AppNotAuthorisedError(RuntimeError):
    """Code tried to read an app nobody has cleared. Fix the registry entry."""

    def __init__(self, key: str, reason: str) -> None:
        super().__init__(
            f"roaming: app {key!r} is not authorised - {reason}. "
            "Complete its entry in app/domain/roaming/apps.py."
        )


@dataclass(frozen=True)
class RoamingApp:
    key: str
    name: str
    #: The company behind it, as ``domain/cpo/identity.py`` names it.
    company: str
    #: cpo_app: a network's own app; emsp_app: an app that mostly shows other
    #: networks' chargers; directory: a map, not an app drivers pay through.
    kind: Kind
    read_via: ReadVia
    #: ``competitor_stations.source`` when ``read_via == "inventory"``.
    inventory_source: str | None = None
    #: True when the app shows roamed chargers under its own brand.
    relabels: bool = False
    terms_url: str | None = None
    terms_note: str | None = None
    #: Set only after a person has read the terms. Off for every app today.
    authorised: bool = False
    note: str = ""

    def check(self) -> None:
        """Raise unless this app may be read."""
        if not self.authorised:
            raise AppNotAuthorisedError(self.key, "it is switched off")
        if not (self.terms_url and self.terms_note):
            raise AppNotAuthorisedError(self.key, "its terms are not recorded")
        if self.read_via == "none":
            raise AppNotAuthorisedError(self.key, "nothing reads it yet")
        if self.read_via == "inventory" and not self.inventory_source:
            raise AppNotAuthorisedError(self.key, "it names no inventory source")


APPS: tuple[RoamingApp, ...] = (
    RoamingApp(
        "chargemod",
        "chargeMOD",
        "chargeMOD",
        "cpo_app",
        "csv",
        note="The home app of our first customers. Read through evcs_poller's "
        "captures (its app API needs a login). Later: its own OCPI partner list "
        "(plan Step 8).",
    ),
    RoamingApp(
        "goec",
        "GO EC",
        "GO EC",
        "cpo_app",
        "inventory",
        inventory_source="goec",
        relabels=True,
        note="Weekly inventory feed. Names every station 'GO EC', roamed or not.",
    ),
    RoamingApp(
        "zeon",
        "Zeon",
        "Zeon",
        "cpo_app",
        "inventory",
        inventory_source="zeon",
        relabels=True,
        note="Weekly inventory feed from zeoncharging.com.",
    ),
    RoamingApp(
        "pulse",
        "Pulse",
        "Pulse Energy",
        "emsp_app",
        "inventory",
        inventory_source="pulse",
        note="Lists 30+ networks by name, ChargeMOD among them - real roaming "
        "evidence. Its public API was switched off (found 2026-12-17), so the data "
        "is frozen at 29 Sep until access is arranged.",
    ),
    RoamingApp(
        "tata_power",
        "Tata Power EZ Charge",
        "Tata Power",
        "cpo_app",
        "inventory",
        inventory_source="tata_power",
        relabels=True,
        note="Loaded by hand (CPO_SOURCES.md); no scheduled refresh.",
    ),
    RoamingApp("statiq", "Statiq", "Statiq", "cpo_app", "none"),
    RoamingApp("kazam", "Kazam", "Kazam", "emsp_app", "none"),
    RoamingApp("electricpe", "ElectricPe", "ElectricPe", "emsp_app", "none"),
    RoamingApp("bolt_earth", "Bolt.Earth", "Bolt.Earth", "cpo_app", "none"),
    RoamingApp("jio_bp", "Jio-bp pulse", "Jio-bp", "cpo_app", "none"),
    RoamingApp(
        "open_charge_map",
        "Open Charge Map",
        "Open Charge Map",
        "directory",
        "inventory",
        inventory_source="open_charge_map",
        note="A public map, not a payment app: it shows where drivers can find a "
        "charger, not that they can pay for it there. Keeps the network's name.",
    ),
)

BY_KEY: dict[str, RoamingApp] = {a.key: a for a in APPS}


def get_app(key: str) -> RoamingApp:
    try:
        return BY_KEY[key]
    except KeyError:
        raise AppNotAuthorisedError(key, "it is not in the registry") from None


def authorised_apps() -> list[RoamingApp]:
    """The apps a sweep may read today. Empty until someone switches one on."""
    out = []
    for app in APPS:
        try:
            app.check()
        except AppNotAuthorisedError:
            continue
        out.append(app)
    return out
