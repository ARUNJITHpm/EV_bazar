"""Does this app's listing show this customer charger? ROAMING_VISIBILITY_PLAN Step 2.

Pure: listings and a target in, one verdict out. No database, no clock.

Levels, strongest first:

    exact       a shared OCPI EVSE id ("IN*CMD*E123"). Authoritative: it wins
                even over a contradicting operator name, because an id is not
                a spelling.
    strong      the listing NAMES our network and the plug set (standards and
                power) is the same, within 30 m - or within 100 m when the
                name agrees too
    probable    within 30 m with the same plug set where the app relabels or
                names nobody (GO EC calls everything "GO EC"); or within 100 m
                with the same name; or within 250 m when the listing also names
                our network. Shown as "probably listed" - a person can
                glance at it; it is never silently promoted.
    unresolved  something within 100 m that none of the above settles - it goes
                to the review queue, and the charger reads "needs review", not
                "not listed"

A name the identity table cannot place ("HPCL eCharge") is neither ours nor
silence: it can only reach the review queue.

**Why 100 m and 250 m, not the plan's 30 m alone** (checked 2026-12-21 against
Open Charge Map's 297 chargeMOD stations and Pulse's 57): the same charger
sits 66-88 m apart in the two feeds with the same name and plugs, and up to
~180 m apart in others, while two DIFFERENT chargeMOD stations sat 25 m apart.
Distance alone cannot separate them; distance plus name plus plugs can.

**No fuzzy merging** (the rule ``cpo/identity.py`` follows). Names match only
when equal after normalising, or when one holds every word of the other and
that is at least two words. A listing that names a DIFFERENT real network is
never ours, however close: two networks share malls and forecourts.

**Missing data never counts as agreement.** No plugs on either side means the
plug test cannot pass; no name means the name test cannot pass; no
coordinates means only an EVSE id can match.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from app.domain.cpo.identity import UNATTRIBUTED, canonical_operator

Level = Literal["exact", "strong", "probable", "unresolved"]
Outcome = Literal["seen", "needs_review", "not_seen"]

STRONG_M = 30.0
PROBABLE_M = 100.0
#: Only for a listing that names our network AND has our charger's name.
NAMED_M = 250.0
EARTH_M = 6_371_008.8

_RANK: dict[Level, int] = {"exact": 0, "strong": 1, "probable": 2, "unresolved": 3}


@dataclass(frozen=True)
class Plug:
    standard: str | None
    power_kw: float | None
    quantity: int = 1


@dataclass(frozen=True)
class Target:
    """A customer charger we watch."""

    id: int
    name: str | None
    lat: float | None
    lng: float | None
    #: The network that runs it, as ``identity.CANONICAL`` spells it ("chargeMOD").
    operator: str | None
    evse_ids: tuple[str, ...] = ()
    plugs: tuple[Plug, ...] = ()


@dataclass(frozen=True)
class Listing:
    """One station as an app lists it."""

    key: str
    name: str | None
    lat: float | None
    lng: float | None
    operator_raw: str | None
    evse_ids: tuple[str, ...] = ()
    plugs: tuple[Plug, ...] = ()


@dataclass(frozen=True)
class AppView:
    """What the matcher needs to know about the app the listings came from."""

    company: str
    relabels: bool


@dataclass(frozen=True)
class Candidate:
    listing_key: str
    level: Level
    distance_m: float | None
    why: str


@dataclass(frozen=True)
class Verdict:
    target_id: int
    outcome: Outcome
    #: The best candidate; None when nothing was within reach.
    best: Candidate | None
    #: Everything else within reach, for the review queue.
    others: tuple[Candidate, ...] = ()


# --- small pure helpers ---------------------------------------------------------


def distance_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance (haversine), metres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_M * math.asin(math.sqrt(a))


def normalise_evse(raw: str) -> str:
    """``IN*CMD*E123``, ``in-cmd-e123`` and ``INCMDE123`` are one id."""
    return re.sub(r"[^A-Z0-9]", "", raw.upper())


def plug_family(raw: str | None) -> str | None:
    """A connector name reduced to its family; None when it does not say."""
    s = (raw or "").lower()
    if not s.strip() or s.strip() in ("null", "unknown", "none", "other"):
        return None
    if "ccs" in s or "combo" in s:
        # India is CCS2; CCS1 only when the name says so ("CCS 150 kW" is not CCS1).
        return "CCS1" if re.search(r"ccs\s*-?\s*1\b|type\s*1", s) else "CCS2"
    if "chademo" in s:
        return "CHAdeMO"
    if "gb/t" in s or "gbt" in s or "dc-001" in s or "bharat dc" in s:
        return "GB/T"
    if "ac-001" in s or "bharat ac" in s:
        return "Bharat AC"
    if "type 2" in s or "type2" in s or "mennekes" in s or "62196" in s:
        return "Type 2"
    if "type 1" in s or "type1" in s or "j1772" in s:
        return "Type 1"
    if "3 pin" in s or "3-pin" in s or "15a" in s or "socket" in s:
        return "3-pin"
    return None


def _expand(plugs: Iterable[Plug], with_standard: bool) -> Counter[tuple[str | None, int]]:
    out: Counter[tuple[str | None, int]] = Counter()
    for p in plugs:
        if p.power_kw is None or p.quantity <= 0:
            continue
        key = (plug_family(p.standard) if with_standard else None, round(p.power_kw))
        out[key] += p.quantity
    return out


def plugs_match(a: Sequence[Plug], b: Sequence[Plug]) -> bool:
    """Same plugs, each with the same power (to the kW). Standards are compared
    only when BOTH sides name every plug's standard; otherwise power alone.
    Either side empty, or any plug without a power: no match."""
    if not a or not b or any(p.power_kw is None for p in (*a, *b)):
        return False
    named = all(plug_family(p.standard) for p in (*a, *b))
    return _expand(a, named) == _expand(b, named)


_NAME_NOISE = {
    "ev",
    "evcs",
    "charging",
    "station",
    "charger",
    "fast",
    "hub",
    "the",
    "point",
    "pvt",
    "ltd",
}


def _words(raw: str | None) -> list[str]:
    text = unicodedata.normalize("NFKD", raw or "").encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z0-9]+", text)


def _drop_phrase(words: list[str], phrase: list[str]) -> list[str]:
    """Remove every run of ``phrase`` - as a whole, so dropping "Pulse Energy"
    keeps the "energy" in "Sihla Energy"."""
    if not phrase:
        return words
    out, i, n = [], 0, len(phrase)
    while i < len(words):
        if words[i : i + n] == phrase:
            i += n
        else:
            out.append(words[i])
            i += 1
    return out


def _name_words(raw: str | None, ignore: Sequence[list[str]]) -> list[str]:
    words = _words(raw)
    for phrase in ignore:
        words = _drop_phrase(words, phrase)
    return [w for w in words if w not in _NAME_NOISE and not re.fullmatch(r"\d+(kw)?", w)]


def names_match(a: str | None, b: str | None, ignore: Iterable[str] = ()) -> bool:
    """Equal after dropping filler and the networks' own names (``ignore``), or
    one holds every word of the other and that is at least two words. Pulse
    writes "chargeMOD | Sihla Energy | Karuvannur", OCM "Sihla Energy EVCS -
    ChargeMOD": the same place once "chargemod" and "evcs" are dropped."""
    skip = [_words(name) for name in ignore if name]
    wa, wb = _name_words(a, skip), _name_words(b, skip)
    if not wa or not wb:
        return False
    if wa == wb or "".join(wa) == "".join(wb):  # "EL shaddai" is "ELShaddai"
        return True
    short, long_ = (set(wa), set(wb)) if len(set(wa)) <= len(set(wb)) else (set(wb), set(wa))
    return len(short) >= 2 and short <= long_


def operator_stance(target_operator: str | None, listing_raw: str | None, app: AppView) -> str:
    """``ours`` | ``silent`` (names nobody, or only the app's own brand on an app
    that relabels) | ``other`` (names a different known network) | ``unknown``
    (a name the identity table cannot place - a person must look)."""
    match = canonical_operator(listing_raw)
    if match.canonical is None:
        return "silent" if match.raw == UNATTRIBUTED else "unknown"
    if target_operator and match.canonical == target_operator:
        return "ours"
    if app.relabels and match.canonical == app.company:
        return "silent"
    return "other"


# --- the verdict ----------------------------------------------------------------


def judge(target: Target, listing: Listing, app: AppView) -> Candidate | None:
    """One listing against one target. None when it is not even a candidate."""
    if target.evse_ids and listing.evse_ids:
        ours = {normalise_evse(e) for e in target.evse_ids}
        if ours & {normalise_evse(e) for e in listing.evse_ids}:
            return Candidate(listing.key, "exact", _dist(target, listing), "same EVSE id")
    d = _dist(target, listing)
    if d is None or d > NAMED_M:
        return None
    stance = operator_stance(target.operator, listing.operator_raw, app)
    if stance == "other":
        return None
    same_name = names_match(target.name, listing.name, (target.operator or "", app.company))
    if d > PROBABLE_M:
        if stance == "ours" and same_name:
            return Candidate(listing.key, "probable", d, "within 250 m, our network, same name")
        return None
    if stance == "unknown":
        return Candidate(
            listing.key, "unresolved", d, f"within 100 m, run by {listing.operator_raw!r}"
        )
    same_plugs = plugs_match(target.plugs, listing.plugs)
    if d <= STRONG_M and same_plugs and stance == "ours":
        return Candidate(listing.key, "strong", d, "within 30 m, our network, same plugs")
    if same_plugs and same_name and stance == "ours":
        return Candidate(listing.key, "strong", d, "within 100 m, our network, same plugs and name")
    if d <= STRONG_M and same_plugs:
        return Candidate(
            listing.key, "probable", d, "within 30 m, same plugs, the app does not name a network"
        )
    if same_name:
        return Candidate(listing.key, "probable", d, "within 100 m, same name")
    return Candidate(listing.key, "unresolved", d, "something within 100 m nothing settles")


def _dist(target: Target, listing: Listing) -> float | None:
    if None in (target.lat, target.lng, listing.lat, listing.lng):
        return None
    return distance_m(target.lat, target.lng, listing.lat, listing.lng)  # type: ignore[arg-type]


def verdict(target: Target, listings: Iterable[Listing], app: AppView) -> Verdict:
    """The target against everything one app lists."""
    found = [c for c in (judge(target, x, app) for x in listings) if c is not None]
    found.sort(key=lambda c: (_RANK[c.level], c.distance_m if c.distance_m is not None else 0.0))
    if not found:
        return Verdict(target.id, "not_seen", None)
    best, others = found[0], tuple(found[1:])
    outcome: Outcome = "needs_review" if best.level == "unresolved" else "seen"
    return Verdict(target.id, outcome, best, others)
