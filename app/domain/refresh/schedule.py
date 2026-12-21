"""When each scheduled data job is due - shared by the worker and the console.

Moved out of ``workers/data_refresh.py`` (2026-12-21) so the console's Jobs
panel reads the SAME period rules the worker runs on, rather than a copy that
could drift. Pure: no database, no clock of its own.

Weekly jobs: Sunday 03:00 IST. Monthly jobs (VAHAN): day 1, 04:00 IST.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
MAX_ATTEMPTS = 3
RETRY_COOLDOWN = dt.timedelta(hours=1)


def is_monthly(job: str) -> bool:
    return job in {"vahan_monthly", "vahan_smoke"}


def period_start(job: str, now: dt.datetime) -> dt.datetime:
    """Start (IST) of the period `now` falls in."""
    local = now.astimezone(IST)
    if is_monthly(job):
        first = local.replace(day=1, hour=4, minute=0, second=0, microsecond=0)
        if local < first:
            first = (first - dt.timedelta(days=1)).replace(day=1)
        return first
    sunday = (local - dt.timedelta(days=(local.weekday() + 1) % 7)).replace(
        hour=3, minute=0, second=0, microsecond=0
    )
    if local < sunday:
        sunday -= dt.timedelta(days=7)
    return sunday


def next_period_start(job: str, now: dt.datetime) -> dt.datetime:
    start = period_start(job, now)
    if is_monthly(job):
        return (start + dt.timedelta(days=32)).replace(day=1)
    return start + dt.timedelta(days=7)


def due_period(job: str, now: dt.datetime) -> str:
    start = period_start(job, now)
    return start.strftime("%Y-%m") if is_monthly(job) else start.date().isoformat()


def next_check(
    job: str, now: dt.datetime, *, settled: bool, last_observed: dt.datetime | None
) -> dt.datetime:
    """When this job next needs the database.

    A settled period (success, or attempts exhausted) waits for the next
    period; an unsettled one waits out the retry cooldown.
    """
    if settled or last_observed is None:
        return next_period_start(job, now)
    if last_observed.tzinfo is None:
        last_observed = last_observed.replace(tzinfo=dt.UTC)
    return last_observed + RETRY_COOLDOWN
