"""GET /api/internal/jobs - the console's Jobs panel (CONSOLE_UPDATE_PLAN Step 4).

Did the scheduled data jobs run and succeed, and how fresh is each source's
data? Read-only; no "run now" button. The work is in
``app/domain/refresh/status.py``, which also explains why it never selects the
run archives (Neon transfer).
"""

from __future__ import annotations

import datetime as dt
import os

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_session
from app.domain.refresh import status
from app.domain.refresh.schedule import MAX_ATTEMPTS

router = APIRouter()


class JobOut(BaseModel):
    job: str
    label: str
    enabled: bool
    #: ok | due | late | running | retrying | failed | never | off
    state: str
    period: str
    period_started_at: dt.datetime
    attempts_this_period: int
    max_attempts: int
    last_success_at: dt.datetime | None
    last_success_period: str | None
    last_failure_at: dt.datetime | None
    last_failure_reason: str | None
    next_due_at: dt.datetime | None
    missed_last_period: bool
    note: str


class SourceOut(BaseModel):
    key: str
    label: str
    where: str
    #: fresh | stale | no schedule | dead | never
    state: str
    rows: int | None
    last_fetch: dt.datetime | None
    newest_item: dt.date | None
    age_days: int | None
    cadence_days: int | None
    note: str


class JobsOut(BaseModel):
    checked_at: dt.datetime
    jobs: list[JobOut]
    sources: list[SourceOut]


@router.get("/jobs", response_model=JobsOut)
def get_jobs(session: Session = Depends(get_session)) -> JobsOut:
    page = status.load(session, dt.datetime.now(dt.UTC), os.environ)
    return JobsOut(
        checked_at=page.checked_at,
        jobs=[JobOut(**vars(j), max_attempts=MAX_ATTEMPTS) for j in page.jobs],
        sources=[SourceOut(**vars(s)) for s in page.sources],
    )
