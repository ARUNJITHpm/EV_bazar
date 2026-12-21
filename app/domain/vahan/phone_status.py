"""VAHAN phone runner progress - what the console shows without the phone plugged in.

The phone posts small reports (``record``); the console reads a summary
(``load`` -> ``summarize``). ``summarize`` is pure - rows and a clock in, a
summary out - so the one judgement that matters is pinned by tests: **long
silence is an alarm**, because a phone whose scheduler was killed says nothing
at all (that is exactly how 2026-11-12..17 were lost).

Since 2026-12-19 there is no night window: ``scripts/phone/worker.sh`` starts a
run whenever the moto is idle (screen off, Wi-Fi, battery ok), freezes it while
the phone is in use and stops it cleanly after 10 minutes frozen. So a quiet
afternoon is normal, and the alarm is a day of silence while work is left -
not a missed 02:00. The ``night`` names below (``reads_per_night``, ``nights``)
are kept for the API's sake; each one now means one run.
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.vahan import VahanMonthlyRegistration, VahanPhoneStatus

IST = dt.timezone(dt.timedelta(hours=5, minutes=30), "IST")
#: No report at all for this long, with the campaign unfinished, is an alarm.
#: A phone in use all day still gets idle stretches (the worker retries an hour
#: after each use), so a full day without one means the worker itself is down.
SILENT_ALARM = dt.timedelta(hours=24)
#: A running run reports every ~10 minutes, and the worker stops one that has
#: been frozen for 10; this long without a report = stalled.
STALE_WHILE_RUNNING = dt.timedelta(minutes=30)
#: The worker stops a run that has been frozen for 10 minutes and says so; a
#: "paused" with no word after this long means the worker died mid-pause.
PAUSE_STALE = dt.timedelta(minutes=30)
NIGHTS_SHOWN = 14
#: This many finished runs in a row with no progress, campaign unfinished, is a
#: stall - the loud failure: the runner keeps starting and ending "+0" (448 for
#: 33 h, 1756 for ~6 h on 2026-12-21), which no silence check notices.
STALL_RUNS = 3
#: Runner events that mean a run is in progress ("resumed" is the worker's).
RUNNING_EVENTS = frozenset({"started", "progress", "resumed"})
#: Worker events that describe the phone rather than the scrape (0028).
WORKER_STATES = frozenset({"paused", "waiting"})
#: Why a run stopped, when that is normal ("deadline" also covers the worker's
#: clean stop after the phone was in use).
ROUTINE_STOPS = frozenset({"complete", "deadline", "some RTOs left for tomorrow"})


@dataclass(frozen=True)
class PhoneReport:
    """One report as the phone sends it."""

    event: str
    phone_time: dt.datetime
    campaign_id: str | None = None
    campaign_kind: str | None = None
    campaign_status: str | None = None
    done: int | None = None
    total: int | None = None
    missing: dict[str, int] | None = None
    done_before: int | None = None
    stopped_because: str | None = None
    night_started_at: dt.datetime | None = None
    #: Worker reports only: the battery when it reported, if readable.
    battery_pct: int | None = None
    #: Runner reports (0028): the campaign's snapshot date - its rows' key in
    #: vahan_monthly_registrations.
    campaign_snapshot: dt.date | None = None


@dataclass(frozen=True)
class StatusRow:
    received_at: dt.datetime
    report: PhoneReport


@dataclass(frozen=True)
class Night:
    started_at: dt.datetime
    ended_at: dt.datetime
    done_before: int | None
    done_after: int | None
    total: int | None
    stopped_because: str | None


@dataclass(frozen=True)
class Summary:
    #: Nothing has ever been reported.
    never_reported: bool
    last_seen_at: dt.datetime | None = None
    last_event: str | None = None
    #: A night is in progress and reported within the last 30 minutes.
    running_now: bool = False
    campaign_id: str | None = None
    campaign_kind: str | None = None
    campaign_status: str | None = None
    done: int | None = None
    total: int | None = None
    missing: dict[str, int] = field(default_factory=dict)
    #: Average reads per finished night, over the nights shown.
    reads_per_night: float | None = None
    nights_left: int | None = None
    #: Plain-language problems, worst first. Empty = all well.
    warnings: list[str] = field(default_factory=list)
    #: What the owner should do next, when there is something.
    next_step: str | None = None
    nights: list[Night] = field(default_factory=list)
    #: What the worker last said about the phone: "paused" (run frozen) or
    #: "waiting" (no run), with its reason and when. None = nothing to add to
    #: running_now / the campaign status.
    phone_state: str | None = None
    phone_state_reason: str | None = None
    phone_state_since: dt.datetime | None = None
    #: Battery from the newest report that carried one.
    battery_pct: int | None = None
    #: Complete campaigns only: are its rows in vahan_monthly_registrations?
    #: None = not complete, or no snapshot date to check by (pre-0028 phone).
    campaign_loaded: bool | None = None


def record(session: Session, report: PhoneReport) -> None:
    session.add(
        VahanPhoneStatus(
            phone_time=report.phone_time,
            event=report.event,
            campaign_id=report.campaign_id,
            campaign_kind=report.campaign_kind,
            campaign_status=report.campaign_status,
            done=report.done,
            total=report.total,
            missing=report.missing,
            done_before=report.done_before,
            stopped_because=report.stopped_because,
            night_started_at=report.night_started_at,
            battery_pct=report.battery_pct,
            campaign_snapshot=report.campaign_snapshot,
        )
    )
    session.commit()


def load(session: Session, now: dt.datetime) -> Summary:
    """The newest report, the newest one about the campaign, the newest with a
    battery reading, and the last few finished runs - a handful of rows.

    The second and third matter because worker reports carry no campaign and
    runner reports no battery: without them a pause would hide the progress
    made before it.
    """
    # id breaks ties: two reports can share a received_at (same second).
    newest = (
        select(VahanPhoneStatus)
        .order_by(VahanPhoneStatus.received_at.desc(), VahanPhoneStatus.id.desc())
        .limit(1)
    )
    latest = session.execute(newest).scalars()
    with_campaign = session.execute(
        newest.where(VahanPhoneStatus.campaign_id.is_not(None))
    ).scalars()
    with_battery = session.execute(
        newest.where(VahanPhoneStatus.battery_pct.is_not(None))
    ).scalars()
    ended = session.execute(
        select(VahanPhoneStatus)
        .where(VahanPhoneStatus.event == "ended")
        .order_by(VahanPhoneStatus.received_at.desc())
        .limit(NIGHTS_SHOWN)
    ).scalars()
    rows = {r.id: r for r in [*latest, *with_campaign, *with_battery, *ended]}
    # In id order, so summarize's stable sort on received_at keeps ties in the
    # order the reports arrived.
    ordered = [_row(rows[i]) for i in sorted(rows)]
    return summarize(ordered, now, loaded=_campaign_loaded(session, ordered))


def _campaign_loaded(session: Session, rows: list[StatusRow]) -> bool | None:
    """Whether the newest campaign, if complete, already has rows in Neon.

    One indexed-ish EXISTS on the snapshot date - a few bytes of transfer.
    """
    rep = next(
        (
            r.report
            for r in sorted(rows, key=lambda r: r.received_at, reverse=True)
            if r.report.campaign_id
        ),
        None,
    )
    if rep is None or rep.campaign_status != "complete" or rep.campaign_snapshot is None:
        return None
    found = session.execute(
        select(VahanMonthlyRegistration.id)
        .where(VahanMonthlyRegistration.snapshot_date == rep.campaign_snapshot)
        .limit(1)
    ).first()
    return found is not None


def _row(r: VahanPhoneStatus) -> StatusRow:
    return StatusRow(
        received_at=_aware(r.received_at),
        report=PhoneReport(
            event=r.event,
            phone_time=_aware(r.phone_time),
            campaign_id=r.campaign_id,
            campaign_kind=r.campaign_kind,
            campaign_status=r.campaign_status,
            done=r.done,
            total=r.total,
            missing=dict(r.missing) if r.missing else None,
            done_before=r.done_before,
            stopped_because=r.stopped_because,
            night_started_at=_aware(r.night_started_at) if r.night_started_at else None,
            battery_pct=r.battery_pct,
            campaign_snapshot=r.campaign_snapshot,
        ),
    )


def _aware(value: dt.datetime) -> dt.datetime:
    # SQLite (tests) hands back naive datetimes; the column is UTC.
    return value if value.tzinfo else value.replace(tzinfo=dt.UTC)


def summarize(rows: list[StatusRow], now: dt.datetime, *, loaded: bool | None = None) -> Summary:
    """The console's view. ``loaded``: for a complete campaign, whether its
    rows are in the database (``load`` looks it up; None = unknown)."""
    if not rows:
        return Summary(
            never_reported=True,
            warnings=[
                "The phone has never reported. Check that the status key is installed "
                "on the phone (install_schedule.sh) and set on the server."
            ],
        )
    rows = sorted(rows, key=lambda r: r.received_at)
    last = rows[-1]
    # An "idle" night (nothing to do) carries no campaign; describe the newest
    # report that does.
    rep = next((r.report for r in reversed(rows) if r.report.campaign_id), last.report)

    nights = [
        Night(
            started_at=r.report.night_started_at or r.report.phone_time,
            ended_at=r.report.phone_time,
            done_before=r.report.done_before,
            done_after=r.report.done,
            total=r.report.total,
            stopped_because=r.report.stopped_because,
        )
        for r in reversed(rows)
        if r.report.event == "ended"
    ][:NIGHTS_SHOWN]

    gains = [
        n.done_after - n.done_before
        for n in nights
        if n.done_after is not None and n.done_before is not None
    ]
    worked = [g for g in gains if g > 0]
    rate = sum(worked) / len(worked) if worked else None
    complete = rep.campaign_status == "complete"
    left = None
    if rate and rep.done is not None and rep.total is not None and not complete:
        left = math.ceil((rep.total - rep.done) / rate)

    in_night = last.report.event in RUNNING_EVENTS
    running = in_night and now - last.received_at <= STALE_WHILE_RUNNING
    worker = last.report if last.report.event in WORKER_STATES else None
    battery = next(
        (r.report.battery_pct for r in reversed(rows) if r.report.battery_pct is not None), None
    )

    warnings: list[str] = []
    silent = now - last.received_at
    if worker and worker.event == "paused" and silent >= PAUSE_STALE:
        warnings.append(
            f"Paused since {last.received_at.astimezone(IST):%d %b %H:%M} "
            f"({worker.stopped_because or 'no reason given'}) and no word since. The "
            "worker resumes or stops a paused run within ~10 minutes, so it may have "
            "died with the run frozen. Check with: ssh moto worker-ctl status"
        )
    elif in_night and not running:
        warnings.append(
            f"The run stopped reporting at {last.received_at.astimezone(IST):%d %b %H:%M} "
            "without finishing - the phone may have lost Wi-Fi, or Android killed "
            "Termux. Check with: ssh moto worker-ctl status"
        )
    elif silent >= SILENT_ALARM and not complete:
        warnings.append(
            f"No report since {last.received_at.astimezone(IST):%d %b %H:%M} "
            f"({silent.days} day{'s' if silent.days != 1 else ''}). The phone may be off "
            "or its worker was stopped. Check with: ssh moto worker-ctl status"
        )
    if nights and (nights[0].stopped_because or "complete") not in ROUTINE_STOPS:
        warnings.append(f"Last run stopped early: {nights[0].stopped_because}.")
    stuck = _stalled_runs(nights)
    if not complete and len(stuck) >= STALL_RUNS:
        oldest = stuck[-1]
        n = f"{len(stuck)}{'+' if len(stuck) == NIGHTS_SHOWN else ''}"
        warnings.append(
            f"Stuck at {oldest.done_after}/{oldest.total or rep.total} since "
            f"{oldest.started_at.astimezone(IST):%d %b %H:%M} ({n} runs, +0). The runner "
            "keeps starting and finding nothing it can read - check "
            "/sdcard/Download/vahan/cron.log on the phone."
        )
    next_step = None
    if complete and loaded:
        next_step = None
    elif complete:
        next_step = (
            f"Campaign {rep.campaign_id} is complete - plug the phone into the laptop "
            "and run scripts.vahan_from_phone --write to load it into the database."
        )

    return Summary(
        never_reported=False,
        last_seen_at=last.received_at,
        last_event=last.report.event,
        running_now=running,
        campaign_id=rep.campaign_id,
        campaign_kind=rep.campaign_kind,
        campaign_status=rep.campaign_status,
        done=rep.done,
        total=rep.total,
        missing=dict(rep.missing or {}),
        reads_per_night=round(rate, 1) if rate is not None else None,
        nights_left=left,
        warnings=warnings,
        next_step=next_step,
        nights=nights,
        phone_state=worker.event if worker else None,
        phone_state_reason=worker.stopped_because if worker else None,
        phone_state_since=last.received_at if worker else None,
        battery_pct=battery,
        campaign_loaded=loaded if complete else None,
    )


def _stalled_runs(nights: list[Night]) -> list[Night]:
    """The newest finished runs in a row that read nothing (newest first)."""
    out: list[Night] = []
    for n in nights:
        if n.done_after is None or n.done_before is None or n.done_after != n.done_before:
            break
        out.append(n)
    return out
