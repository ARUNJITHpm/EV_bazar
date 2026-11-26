"""VAHAN phone runner progress - what the console shows without the phone plugged in.

The phone posts small reports (``record``); the console reads a summary
(``load`` -> ``summarize``). ``summarize`` is pure - rows and a clock in, a
summary out - so the one judgement that matters is pinned by tests: **silence
after the nightly window is an alarm**, because a phone whose scheduler was
killed says nothing at all (that is exactly how 2026-11-12..17 were lost).
"""

from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.vahan import VahanPhoneStatus

IST = dt.timezone(dt.timedelta(hours=5, minutes=30), "IST")
#: The runner's window starts at 02:00 IST; cron retries at 03, 04 and 05.
NIGHT_START = dt.time(2, 0)
#: How long after 02:00 a missing report becomes an alarm. Covers a phone that
#: was off at 02:00 and caught the 03:00 retry.
GRACE = dt.timedelta(hours=1, minutes=30)
#: A running night reports every ~10 minutes; this long without one = stalled.
STALE_WHILE_RUNNING = dt.timedelta(minutes=30)
NIGHTS_SHOWN = 14
#: Why a night stopped, when that is normal.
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
        )
    )
    session.commit()


def load(session: Session, now: dt.datetime) -> Summary:
    """The newest report plus the last few finished nights - a handful of rows."""
    latest = session.execute(
        select(VahanPhoneStatus).order_by(VahanPhoneStatus.received_at.desc()).limit(1)
    ).scalars()
    ended = session.execute(
        select(VahanPhoneStatus)
        .where(VahanPhoneStatus.event == "ended")
        .order_by(VahanPhoneStatus.received_at.desc())
        .limit(NIGHTS_SHOWN)
    ).scalars()
    rows = {r.id: r for r in [*latest, *ended]}
    return summarize([_row(r) for r in rows.values()], now)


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
        ),
    )


def _aware(value: dt.datetime) -> dt.datetime:
    # SQLite (tests) hands back naive datetimes; the column is UTC.
    return value if value.tzinfo else value.replace(tzinfo=dt.UTC)


def last_window_start(now: dt.datetime) -> dt.datetime:
    """The most recent 02:00 IST at or before ``now``."""
    local = now.astimezone(IST)
    start = dt.datetime.combine(local.date(), NIGHT_START, IST)
    if start > local:
        start -= dt.timedelta(days=1)
    return start


def summarize(rows: list[StatusRow], now: dt.datetime) -> Summary:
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

    in_night = last.report.event in ("started", "progress")
    running = in_night and now - last.received_at <= STALE_WHILE_RUNNING

    warnings: list[str] = []
    window = last_window_start(now)
    if now - window >= GRACE and last.received_at < window:
        warnings.append(
            f"No report since {last.received_at.astimezone(IST):%d %b %H:%M}: the "
            f"{window:%d %b} 02:00 run did not start. The phone may be off, out of "
            "data, or its scheduler was stopped."
        )
    elif in_night and not running:
        warnings.append(
            f"The night run stopped reporting at {last.received_at.astimezone(IST):%H:%M} "
            "without finishing - the phone may have lost data or killed Termux."
        )
    if nights and (nights[0].stopped_because or "complete") not in ROUTINE_STOPS:
        warnings.append(f"Last night stopped early: {nights[0].stopped_because}.")
    next_step = None
    if complete:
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
    )
