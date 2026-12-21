"""One label per charger and app, and what changed when. ROAMING_VISIBILITY_PLAN Step 4.

Pure: sightings and declared tie-ups in, a label and a change log out.

**Labels** (plan Step 0):

    listed              a tie-up is on record and the app shows the charger
    showing_no_tie_up   the app shows it, no tie-up on record (often via a hub)
    tie_up_not_showing  a tie-up is on record, the app does not show it
    removed             it used to show; two complete sweeps in a row without it
    not_listed          no tie-up, never seen - the ordinary "not there"
    needs_review        the latest sweep found something nearby nothing settles
    not_checked         the latest sweep of that app failed or was partial

**Never "not listed" from a failed sweep.** A failed or partial sweep writes
``not_checked`` sightings; they are skipped when deciding what the app shows,
and the label says "not checked" until a complete sweep looks again - with the
last known label beside it.

**Removed needs two misses.** One complete sweep without the charger is a blip
(a feed hiccup, a charger briefly offline); the label stays and ``missed_last``
says so. Two in a row is a removal. Seen again afterwards: listed again.

**Tie-ups are append-only rows.** For each (home app, partner app, charger or
whole network) the latest recorded row is the one in force; a row for one
charger overrides the network-wide one, so "chargeMOD and GO EC have a tie-up,
except they don't share this charger" is one extra row.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.domain.roaming.match import Level

Result = Literal["seen", "not_seen", "needs_review", "not_checked"]
Label = Literal[
    "listed",
    "showing_no_tie_up",
    "tie_up_not_showing",
    "removed",
    "not_listed",
    "needs_review",
    "not_checked",
]
ChangeKind = Literal["appeared", "removed", "listed_again", "tie_up_started", "tie_up_ended"]

#: Complete sweeps in a row without the charger before it counts as removed.
REMOVED_AFTER = 2


@dataclass(frozen=True)
class Sighting:
    """One sweep's answer for one charger in one app."""

    at: dt.datetime
    result: Result
    level: Level | None = None


@dataclass(frozen=True)
class Agreement:
    """One declared tie-up row. Rows are never edited; the latest recorded wins."""

    home_app: str
    partner_app: str
    #: None = the whole home network.
    target_id: int | None
    starts_on: dt.date
    ends_on: dt.date | None
    recorded_at: dt.datetime


@dataclass(frozen=True)
class Status:
    target_id: int
    app: str
    label: Label
    #: How sure the last sighting was ("exact", "strong", "probable").
    level: Level | None
    last_checked_at: dt.datetime | None
    last_seen_at: dt.datetime | None
    #: Shown, but the latest complete sweep did not find it (one miss).
    missed_last: bool
    #: When the label is ``not_checked``: what it was before.
    last_known: Label | None
    tie_up: bool


@dataclass(frozen=True)
class Change:
    target_id: int
    app: str
    at: dt.datetime
    kind: ChangeKind


def tie_up_on(
    agreements: Sequence[Agreement], home: str, partner: str, target_id: int, day: dt.date
) -> bool:
    """Is a tie-up in force for this charger in this app on ``day``?"""

    def latest(for_target: int | None) -> Agreement | None:
        rows = [
            a
            for a in agreements
            if a.home_app == home and a.partner_app == partner and a.target_id == for_target
        ]
        return max(rows, key=lambda a: a.recorded_at) if rows else None

    row = latest(target_id) or latest(None)
    if row is None:
        return False
    return row.starts_on <= day and (row.ends_on is None or day < row.ends_on)


def fold(
    target_id: int,
    app: str,
    home_app: str,
    sightings: Sequence[Sighting],
    agreements: Sequence[Agreement],
    today: dt.date,
) -> tuple[Status, list[Change]]:
    """The label for one charger in one app, and its change log, oldest first."""
    history = sorted(sightings, key=lambda s: s.at)
    # The charger's own app needs no tie-up to show it.
    tie_up = app == home_app or tie_up_on(agreements, home_app, app, target_id, today)
    changes: list[Change] = []

    showing = was_removed = False
    seen_ever = False
    misses = 0
    level: Level | None = None
    last_seen: dt.datetime | None = None
    last_checked: dt.datetime | None = None
    last_review = False
    for s in history:
        if s.result == "not_checked":
            continue
        last_checked = s.at
        last_review = s.result == "needs_review"
        if s.result == "seen":
            if not showing:
                changes.append(
                    Change(target_id, app, s.at, "listed_again" if was_removed else "appeared")
                )
            showing, seen_ever, misses = True, True, 0
            level, last_seen = s.level, s.at
        elif s.result == "not_seen":
            misses += 1
            if showing and misses >= REMOVED_AFTER:
                showing, was_removed = False, True
                changes.append(Change(target_id, app, s.at, "removed"))

    label: Label
    if last_checked is None:
        label = "not_checked"
    elif last_review:
        label = "needs_review"
    elif showing:
        label = "listed" if tie_up else "showing_no_tie_up"
    elif seen_ever:
        label = "removed"
    else:
        label = "tie_up_not_showing" if tie_up else "not_listed"

    last_known: Label | None = None
    if history and history[-1].result == "not_checked" and last_checked is not None:
        last_known, label = label, "not_checked"

    changes.extend(_tie_up_changes(target_id, app, home_app, agreements, today))
    changes.sort(key=lambda c: c.at)
    return (
        Status(
            target_id=target_id,
            app=app,
            label=label,
            level=level if showing else None,
            last_checked_at=last_checked,
            last_seen_at=last_seen,
            missed_last=showing and misses > 0,
            last_known=last_known,
            tie_up=tie_up,
        ),
        changes,
    )


def _tie_up_changes(
    target_id: int, app: str, home_app: str, agreements: Sequence[Agreement], today: dt.date
) -> list[Change]:
    """Starts and ends of the tie-up in force for this charger, up to today."""
    if app == home_app:
        return []
    own = [a for a in agreements if a.home_app == home_app and a.partner_app == app]
    rows = [a for a in own if a.target_id == target_id] or [a for a in own if a.target_id is None]
    if not rows:
        return []
    row = max(rows, key=lambda a: a.recorded_at)
    out = []
    if row.starts_on <= today:
        out.append(Change(target_id, app, _midnight(row.starts_on), "tie_up_started"))
    if row.ends_on is not None and row.ends_on <= today:
        out.append(Change(target_id, app, _midnight(row.ends_on), "tie_up_ended"))
    return out


def _midnight(day: dt.date) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(), dt.UTC)
