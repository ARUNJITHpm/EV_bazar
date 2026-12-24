"""How the scheduled data jobs did, and how fresh each source's data is.

The console's Jobs panel. Two questions, kept apart because the answers differ:

    jobs        did the weekly/monthly jobs run, and succeed? (data_refresh_events)
    freshness   when did each source's data last change?       (the data tables)

"Succeeded" is not "fresh": the CEA job succeeds every week with
"already stored" while CEA's newest report is months old, and Pulse is frozen
because its upstream API was switched off - no job failure says either.

**Transfer discipline (Neon's free 5 GB/month).** Every query here returns a
handful of rows. ``data_refresh_events.archive`` holds a multi-MB zip per run and
is never selected; neither is the whole ``payload`` (the inventory payload
carries a full manifest) - only the few small keys read through ``->>``. One
careless ``select *`` of twelve rows cost ~40 MB on 2026-12-21.

The folds are pure (rows and a clock in, a page out) so every judgement is
pinned by tests; ``load`` is the only part that touches the database.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.domain.refresh.schedule import (
    MAX_ATTEMPTS,
    RETRY_COOLDOWN,
    due_period,
    next_period_start,
    period_start,
)
from app.models.cea import CeaEvConsumption
from app.models.charger_status import ChargerStatusEvent
from app.models.charging import Charger, Station
from app.models.competitors import CompetitorStation
from app.models.data_refresh import DataRefreshEvent
from app.models.vahan import VahanEvRegistration, VahanMonthlyRegistration

# --- jobs -----------------------------------------------------------------------

#: ok        this period's run succeeded
#: due       this period began, nothing yet - the worker runs it when it next looks
#: late      as "due", but LATE_AFTER has passed (Space asleep, or worker stopped)
#: running   a run started recently and has not ended
#: retrying  failed this period, attempts left (one hour apart)
#: failed    failed this period, all MAX_ATTEMPTS used - waits for next period
#: never     switched on, but no run in EVENTS_SINCE (70 days) - only that
#:           window is read, so it may have run long before
#: off       switched off by its environment variable
JobState = Literal["ok", "due", "late", "running", "retrying", "failed", "never", "off"]

#: A "started" row with no end this long after is an interrupted attempt (the
#: Space slept or restarted mid-run), not a run in progress. The longest job
#: (VAHAN monthly) is capped at four hours.
RUNNING_MAX = dt.timedelta(hours=5)
#: Nothing yet in this period this long after it began = late. The Space
#: sleeps when idle and catches up when woken, so an hour or two is normal.
LATE_AFTER = dt.timedelta(hours=6)
#: How far back events are read: covers this and last period of a monthly job.
EVENTS_SINCE = dt.timedelta(days=70)


@dataclass(frozen=True)
class JobSpec:
    job: str
    label: str
    #: The environment switch the worker reads, and its default.
    env: str
    default_on: bool
    note: str


JOBS: tuple[JobSpec, ...] = (
    JobSpec(
        "stations_weekly",
        "Station inventory (Open Charge Map)",
        "STATION_REFRESH_ENABLED",
        True,
        "Updates competitor_stations. GO EC and Zeon are paused until they agree; Pulse and "
        "Tata Power are not part of it.",
    ),
    JobSpec(
        "cea_ev_weekly",
        "CEA EV charging report",
        "CEA_EV_ENABLED",
        True,
        "Checks CEA's listing weekly; 'nothing new' is a success, because CEA "
        "publishes irregularly and 2-5 months late.",
    ),
    JobSpec(
        "vahan_smoke",
        "VAHAN server smoke test",
        "VAHAN_SERVER_SMOKE",
        False,
        "VAHAN refuses datacenter IPs, so VAHAN runs on the moto instead.",
    ),
    JobSpec(
        "vahan_monthly",
        "VAHAN monthly on the server",
        "VAHAN_SERVER_ENABLED",
        False,
        "Off by design: the moto's campaigns replace it.",
    ),
)


@dataclass(frozen=True)
class JobEvent:
    """One data_refresh_events row, reduced to what the panel reads."""

    job: str
    period: str
    attempt: int
    outcome: str
    observed_at: dt.datetime
    #: Why it failed, from the payload's small keys (reason / error_type /
    #: returncode); None on success.
    reason: str | None = None


@dataclass(frozen=True)
class JobStatus:
    job: str
    label: str
    enabled: bool
    state: JobState
    #: The period the schedule says is current ("2026-12-20", "2026-12").
    period: str
    period_started_at: dt.datetime
    attempts_this_period: int
    last_success_at: dt.datetime | None
    last_success_period: str | None
    last_failure_at: dt.datetime | None
    last_failure_reason: str | None
    #: When the worker will next look at it; None when it is off.
    next_due_at: dt.datetime | None
    #: The PREVIOUS period ended without a success (the red row).
    missed_last_period: bool
    note: str


def job_events_query(since: dt.datetime) -> Select[tuple[object, ...]]:
    """Small columns only - never ``archive``, never the whole ``payload``."""
    p = DataRefreshEvent.payload
    return (
        select(
            DataRefreshEvent.job,
            DataRefreshEvent.period,
            DataRefreshEvent.attempt,
            DataRefreshEvent.outcome,
            DataRefreshEvent.observed_at,
            p["reason"].as_string(),
            p["error_type"].as_string(),
            p["returncode"].as_string(),
        )
        .where(DataRefreshEvent.observed_at >= since)
        .order_by(DataRefreshEvent.observed_at, DataRefreshEvent.id)
    )


def _reason(reason: str | None, error_type: str | None, returncode: str | None) -> str | None:
    if reason:
        return reason
    if error_type:
        return f"error: {error_type}"
    if returncode:
        return f"exit code {returncode}"
    return None


def _aware(value: dt.datetime) -> dt.datetime:
    # SQLite (tests) hands back naive datetimes; the column is UTC.
    return value if value.tzinfo else value.replace(tzinfo=dt.UTC)


def load_job_events(session: Session, now: dt.datetime) -> list[JobEvent]:
    rows = session.execute(job_events_query(now - EVENTS_SINCE)).all()
    return [
        JobEvent(
            job=str(r[0]),
            period=str(r[1]),
            attempt=int(r[2]),
            outcome=str(r[3]),
            observed_at=_aware(r[4]),
            reason=None if r[3] in ("success", "started") else _reason(r[5], r[6], r[7]),
        )
        for r in rows
    ]


def enabled_jobs(environ: Mapping[str, str]) -> dict[str, bool]:
    """The worker's own switches (workers/data_refresh.py, deploy/start.sh)."""
    out = {}
    for spec in JOBS:
        raw = environ.get(spec.env)
        out[spec.job] = spec.default_on if raw is None else raw.strip().lower() == "true"
    return out


def fold_job(
    spec: JobSpec, events: Sequence[JobEvent], now: dt.datetime, enabled: bool
) -> JobStatus:
    """One job's row. ``events`` are this job's, oldest first."""
    period = due_period(spec.job, now)
    started = period_start(spec.job, now)
    previous = due_period(spec.job, started - dt.timedelta(minutes=1))
    if spec.job == "vahan_smoke":
        # The worker suffixes the smoke period with a revision ("2026-12-v1").
        current = [e for e in events if e.period.startswith(period)]
        before = [e for e in events if e.period.startswith(previous)]
    else:
        current = [e for e in events if e.period == period]
        before = [e for e in events if e.period == previous]

    successes = [e for e in events if e.outcome == "success"]
    failures = [e for e in events if e.outcome not in ("success", "started")]
    attempts = max((e.attempt for e in current), default=0)
    latest = current[-1] if current else None

    state: JobState
    next_due: dt.datetime | None
    if not enabled:
        state, next_due = "off", None
    elif any(e.outcome == "success" for e in current):
        state, next_due = "ok", next_period_start(spec.job, now)
    elif latest and latest.outcome == "started" and now - latest.observed_at < RUNNING_MAX:
        state, next_due = "running", None
    elif current and attempts >= MAX_ATTEMPTS:
        state, next_due = "failed", next_period_start(spec.job, now)
    elif latest:
        state, next_due = "retrying", latest.observed_at + RETRY_COOLDOWN
    elif not events:
        state, next_due = "never", started
    elif now - started >= LATE_AFTER:
        state, next_due = "late", started
    else:
        state, next_due = "due", started

    # "Missed last period" only for a job that was alive then: it ran in that
    # period, or before it. A job switched on this week did not miss last week.
    previous_started = period_start(spec.job, started - dt.timedelta(minutes=1))
    alive_then = bool(before) or any(e.observed_at < previous_started for e in events)
    missed = enabled and alive_then and not any(e.outcome == "success" for e in before)
    last_failure = failures[-1] if failures else None
    return JobStatus(
        job=spec.job,
        label=spec.label,
        enabled=enabled,
        state=state,
        period=period,
        period_started_at=started,
        attempts_this_period=attempts,
        last_success_at=successes[-1].observed_at if successes else None,
        last_success_period=successes[-1].period if successes else None,
        last_failure_at=last_failure.observed_at if last_failure else None,
        last_failure_reason=last_failure.reason if last_failure else None,
        next_due_at=next_due,
        missed_last_period=missed,
        note=spec.note,
    )


def fold_jobs(
    events: Sequence[JobEvent], now: dt.datetime, enabled: Mapping[str, bool]
) -> list[JobStatus]:
    return [
        fold_job(spec, [e for e in events if e.job == spec.job], now, enabled.get(spec.job, False))
        for spec in JOBS
    ]


# --- freshness ------------------------------------------------------------------

Freshness = Literal["fresh", "stale", "no schedule", "dead", "never"]
#: Slack on top of a source's cadence before it reads as stale: a Space asleep
#: over the weekend, a retry next hour.
GRACE = dt.timedelta(days=3)


@dataclass(frozen=True)
class SourceCount:
    """One aggregate row: the newest timestamp a source's data carries."""

    key: str
    rows: int | None
    #: When we last fetched / ingested it.
    last_fetch: dt.datetime | None
    #: The newest thing the data is ABOUT (CEA report month, VAHAN snapshot),
    #: when that differs from when we fetched it.
    newest_item: dt.date | None = None


@dataclass(frozen=True)
class SourceSpec:
    key: str
    label: str
    where: str
    #: Expected refresh interval; None = nothing refreshes it on a schedule.
    cadence: dt.timedelta | None = None
    #: Judge age by ``newest_item`` (what the data is about) instead of fetch time.
    by_item: bool = False
    #: Upstream is known to be gone: shown as dead whatever its age.
    dead: str | None = None
    note: str = ""


SOURCES: tuple[SourceSpec, ...] = (
    SourceSpec(
        "open_charge_map",
        "Open Charge Map",
        "competitor_stations",
        dt.timedelta(days=7),
        note="Weekly, by the station inventory job.",
    ),
    SourceSpec(
        "goec",
        "GO EC",
        "competitor_stations",
        note="Paused 2026-12-24 until the operator agrees. Not used in customer reports.",
    ),
    SourceSpec(
        "zeon",
        "Zeon",
        "competitor_stations",
        note="Paused 2026-12-24 until the operator agrees. Not used in customer reports.",
    ),
    SourceSpec(
        "pulse",
        "Pulse Energy",
        "competitor_stations",
        dead="Pulse switched its public API off (HTTP 500 'endpoint has been disabled', "
        "found 2026-12-17). Frozen at its last load until API access is arranged.",
    ),
    SourceSpec(
        "tata_power",
        "Tata Power EZ Charge",
        "competitor_stations",
        note="No scheduled job: its web API needs the app's embedded credential "
        "(CPO_SOURCES.md), so it is loaded by hand.",
    ),
    SourceSpec(
        "network",
        "Combined network (stations / chargers)",
        "stations, chargers",
        note="Rebuilt by hand (scripts/backfill_network.py). The weekly job refreshes "
        "the per-feed inventory above, not this combined list.",
    ),
    SourceSpec(
        "cea",
        "CEA EV charging report",
        "cea_ev_consumption",
        dt.timedelta(days=180),
        by_item=True,
        note="Judged by the newest report month. CEA publishes 2-5 months late, so up "
        "to ~6 months is normal; the weekly job only adds what CEA has published.",
    ),
    SourceSpec(
        "vahan_yearly",
        "VAHAN yearly",
        "vahan_ev_registrations",
        dt.timedelta(days=45),
        by_item=True,
        note="Judged by snapshot date. Filled from the moto's campaigns "
        "(scripts.vahan_from_phone), once a campaign is complete.",
    ),
    SourceSpec(
        "vahan_monthly",
        "VAHAN month-wise",
        "vahan_monthly_registrations",
        dt.timedelta(days=45),
        by_item=True,
        note="Judged by snapshot date. The moto runs one campaign a month from the 1st.",
    ),
    SourceSpec(
        "live_status",
        "Live connector status",
        "charger_status_events",
        dt.timedelta(hours=1),
        note="Written only by the poller here, which is off (SCRAPER_ENABLED). "
        "evcs_poller (ChargeMOD, goec) writes SQLite on the PC/moto, not this database.",
    ),
)


@dataclass(frozen=True)
class SourceFreshness:
    key: str
    label: str
    where: str
    state: Freshness
    rows: int | None
    last_fetch: dt.datetime | None
    newest_item: dt.date | None
    #: Days since the date the state was judged by.
    age_days: int | None
    cadence_days: int | None
    note: str


def fold_source(spec: SourceSpec, count: SourceCount | None, now: dt.datetime) -> SourceFreshness:
    rows = count.rows if count else None
    last = count.last_fetch if count else None
    item = count.newest_item if count else None
    judged: dt.datetime | None
    if spec.by_item:
        judged = dt.datetime.combine(item, dt.time(), dt.UTC) if item else None
    else:
        judged = last
    age = now - judged if judged else None

    state: Freshness
    if count is None or not rows or judged is None:
        state = "never"
    elif spec.dead:
        state = "dead"
    elif spec.cadence is None:
        state = "no schedule"
    elif age is not None and age > spec.cadence + GRACE:
        state = "stale"
    else:
        state = "fresh"
    return SourceFreshness(
        key=spec.key,
        label=spec.label,
        where=spec.where,
        state=state,
        rows=rows,
        last_fetch=last,
        newest_item=item,
        age_days=age.days if age is not None else None,
        cadence_days=spec.cadence.days if spec.cadence and spec.cadence.days else None,
        note=spec.dead or spec.note,
    )


def fold_freshness(counts: Sequence[SourceCount], now: dt.datetime) -> list[SourceFreshness]:
    by_key = {c.key: c for c in counts}
    known = {s.key for s in SOURCES}
    out = [fold_source(s, by_key.get(s.key), now) for s in SOURCES]
    # A competitor feed nobody described (a new loader) still shows - as
    # unscheduled - rather than silently vanishing from the panel.
    for c in counts:
        if c.key not in known:
            spec = SourceSpec(c.key, c.key, "competitor_stations", note="Not described yet.")
            out.append(fold_source(spec, c, now))
    return out


def load_source_counts(session: Session) -> list[SourceCount]:
    """One aggregate per table - a few rows of transfer in all."""
    out: list[SourceCount] = []
    for source, last, n in session.execute(
        select(
            CompetitorStation.source,
            func.max(CompetitorStation.fetched_at),
            func.count(),
        ).group_by(CompetitorStation.source)
    ).all():
        out.append(SourceCount(str(source), int(n), _aware(last) if last else None))

    stations, s_last = session.execute(select(func.count(), func.max(Station.updated_at))).one()
    chargers, c_last = session.execute(select(func.count(), func.max(Charger.updated_at))).one()
    lasts = [_aware(x) for x in (s_last, c_last) if x]
    out.append(SourceCount("network", int(stations) + int(chargers), max(lasts) if lasts else None))

    dated = (
        ("cea", CeaEvConsumption.fetched_at, CeaEvConsumption.report_month),
        ("vahan_yearly", VahanEvRegistration.ingested_at, VahanEvRegistration.snapshot_date),
        (
            "vahan_monthly",
            VahanMonthlyRegistration.ingested_at,
            VahanMonthlyRegistration.snapshot_date,
        ),
    )
    for key, stamp, item in dated:
        n, last, newest = session.execute(
            select(func.count(), func.max(stamp), func.max(item))
        ).one()
        out.append(SourceCount(key, int(n), _aware(last) if last else None, newest))

    # max() only, never count(): this is the one table that grows without bound.
    last_event = session.execute(select(func.max(ChargerStatusEvent.observed_at))).scalar()
    out.append(
        SourceCount(
            "live_status", 1 if last_event else 0, _aware(last_event) if last_event else None
        )
    )
    return out


# --- the page -------------------------------------------------------------------


@dataclass(frozen=True)
class JobsPage:
    checked_at: dt.datetime
    jobs: list[JobStatus] = field(default_factory=list)
    sources: list[SourceFreshness] = field(default_factory=list)


def load(session: Session, now: dt.datetime, environ: Mapping[str, str]) -> JobsPage:
    return JobsPage(
        checked_at=now,
        jobs=fold_jobs(load_job_events(session, now), now, enabled_jobs(environ)),
        sources=fold_freshness(load_source_counts(session), now),
    )
