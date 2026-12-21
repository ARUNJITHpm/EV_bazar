"""GET /api/internal/db-transfer - the month's estimated Neon network transfer.

A rough in-app estimate against the free plan's 5 GB (owner's call 2026-12-21,
CONSOLE_UPDATE_PLAN Step 6). How it is counted, and what it cannot see, is in
``app/metering/db_transfer.py``.
"""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db import get_session
from app.metering import db_transfer

router = APIRouter()


class TransferSourceOut(BaseModel):
    #: space | elsewhere
    host_kind: str
    process: str
    bytes_est: int
    queries: int


class TransferOut(BaseModel):
    month_start: dt.datetime
    counted_since: dt.datetime | None
    bytes_est: int
    queries: int
    cap_bytes: int
    share: float
    projected_bytes: int | None
    projected_share: float | None
    warn_share: float
    #: no data | ok | warn
    state: str
    by_source: list[TransferSourceOut]


@router.get("/db-transfer", response_model=TransferOut)
def get_db_transfer(session: Session = Depends(get_session)) -> TransferOut:
    m = db_transfer.load_month(session, dt.datetime.now(dt.UTC))
    fields = {k: v for k, v in vars(m).items() if k != "by_source"}
    return TransferOut(
        **fields,
        warn_share=db_transfer.WARN_SHARE,
        by_source=[TransferSourceOut(**vars(s)) for s in m.by_source],
    )
