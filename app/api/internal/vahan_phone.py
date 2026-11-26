"""VAHAN phone runner progress - the phone writes, the console reads.

Two routers, mounted apart in ``api/internal/__init__.py``:

    ingest_router   POST /vahan/phone-report - OPEN to the session guard, because
                    the phone holds no console login. It needs the upload-only
                    key instead (``VAHAN_PHONE_TOKEN``, header
                    ``X-Vahan-Phone-Token``), can append one small progress row
                    and nothing else, and is throttled like every open write.
                    No key configured = the route does not exist (404).
    router          GET /vahan/phone-status - guarded console read.

Progress only. The scraped numbers still reach the database solely through
``scripts.vahan_from_phone`` once a campaign is complete.
"""

from __future__ import annotations

import datetime as dt
import hmac
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_session
from app.domain.vahan import phone_status

ingest_router = APIRouter()
router = APIRouter()


def require_phone_token(
    settings: Settings = Depends(get_settings),
    x_vahan_phone_token: str | None = Header(default=None),
) -> None:
    expected = settings.vahan_phone_token
    if not expected:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    if not x_vahan_phone_token or not hmac.compare_digest(
        x_vahan_phone_token.encode(), expected.encode()
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Bad phone token")


class PhoneReportIn(BaseModel):
    event: Literal["started", "progress", "ended", "idle"]
    phone_time: dt.datetime
    campaign_id: str | None = Field(default=None, max_length=48)
    campaign_kind: str | None = Field(default=None, max_length=16)
    campaign_status: str | None = Field(default=None, max_length=16)
    done: int | None = Field(default=None, ge=0, le=1_000_000)
    total: int | None = Field(default=None, ge=0, le=1_000_000)
    missing: dict[str, int] | None = Field(default=None, max_length=12)
    done_before: int | None = Field(default=None, ge=0, le=1_000_000)
    stopped_because: str | None = Field(default=None, max_length=160)
    night_started_at: dt.datetime | None = None


@ingest_router.post(
    "/vahan/phone-report",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_phone_token)],
)
def post_phone_status(body: PhoneReportIn, session: Session = Depends(get_session)) -> None:
    missing = {k[:80]: v for k, v in (body.missing or {}).items()} or None
    phone_status.record(
        session, phone_status.PhoneReport(**body.model_dump(exclude={"missing"}), missing=missing)
    )


class NightOut(BaseModel):
    started_at: dt.datetime
    ended_at: dt.datetime
    done_before: int | None
    done_after: int | None
    total: int | None
    stopped_because: str | None


class PhoneStatusOut(BaseModel):
    checked_at: dt.datetime
    never_reported: bool
    last_seen_at: dt.datetime | None
    #: started | progress | ended | idle
    last_event: str | None
    running_now: bool
    campaign_id: str | None
    campaign_kind: str | None
    campaign_status: str | None
    done: int | None
    total: int | None
    #: Reads still missing per job (CSV name -> count).
    missing: dict[str, int]
    reads_per_night: float | None
    nights_left: int | None
    warnings: list[str]
    next_step: str | None
    nights: list[NightOut]


@router.get("/vahan/phone-status", response_model=PhoneStatusOut)
def get_phone_status(session: Session = Depends(get_session)) -> PhoneStatusOut:
    now = dt.datetime.now(dt.UTC)
    s = phone_status.load(session, now)
    return PhoneStatusOut(
        checked_at=now,
        never_reported=s.never_reported,
        last_seen_at=s.last_seen_at,
        last_event=s.last_event,
        running_now=s.running_now,
        campaign_id=s.campaign_id,
        campaign_kind=s.campaign_kind,
        campaign_status=s.campaign_status,
        done=s.done,
        total=s.total,
        missing=s.missing,
        reads_per_night=s.reads_per_night,
        nights_left=s.nights_left,
        warnings=s.warnings,
        next_step=s.next_step,
        nights=[NightOut(**vars(n)) for n in s.nights],
    )
