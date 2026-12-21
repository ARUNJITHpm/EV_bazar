"""VAHAN phone runner progress - the console's view of a phone it cannot reach.

What is worth pinning: a day of silence with work left is an alarm (a phone
whose scheduler was killed says nothing - 2026-11-12..17 were lost that way),
while a quiet afternoon is not - since 2026-12-19 the phone runs whenever it is
idle, not in a 02:00 window. A run that stops reporting mid-run is flagged, and
the upload route takes the phone's key and nothing else.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth import hash_password
from app.config import Settings, get_settings
from app.db import get_session
from app.domain.vahan.phone_status import (
    IST,
    PhoneReport,
    StatusRow,
    summarize,
)
from app.main import create_app
from app.models.base import Base
from app.models.vahan import VahanPhoneStatus

TOKEN = "phone-upload-key-for-tests"


def at(day: int, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime(2026, 11, day, hour, minute, tzinfo=IST)


def row(when: dt.datetime, event: str, **kw: object) -> StatusRow:
    fields: dict[str, object] = {
        "campaign_id": "2026-11-backfill",
        "campaign_kind": "backfill",
        "campaign_status": "running",
        "done": 100,
        "total": 1760,
    }
    fields.update(kw)
    return StatusRow(
        received_at=when,
        report=PhoneReport(event=event, phone_time=when, **fields),  # type: ignore[arg-type]
    )


def night(day: int, before: int, after: int, reason: str = "deadline") -> list[StatusRow]:
    start = at(day, 2, 0)
    return [
        row(start, "started", done=before),
        row(
            at(day, 5, 59),
            "ended",
            done=after,
            done_before=before,
            stopped_because=reason,
            night_started_at=start,
        ),
    ]


# --- the pure summary ---------------------------------------------------------


def test_never_reported_is_a_warning_not_a_blank() -> None:
    s = summarize([], at(18, 10))
    assert s.never_reported
    assert s.warnings


def test_a_quiet_day_is_not_an_alarm_but_a_silent_one_is() -> None:
    rows = night(16, 0, 200)  # last report 16 Nov 05:59
    # No 02:00 window any more: the next morning, or a busy day, is normal.
    assert summarize(rows, at(17, 4)).warnings == []
    assert summarize(rows, at(17, 5, 58)).warnings == []
    # A full day without one report, work still left -> the worker is down.
    s = summarize(rows, at(17, 6))
    assert len(s.warnings) == 1
    assert "No report since 16 Nov 05:59 (1 day)" in s.warnings[0]
    assert "worker-ctl status" in s.warnings[0]
    assert "(3 days)" in summarize(rows, at(19, 7)).warnings[0]


def test_silence_after_a_finished_campaign_is_not_an_alarm() -> None:
    rows = night(16, 1700, 1760, reason="complete")
    rows[-1] = row(
        at(16, 5, 59),
        "ended",
        done=1760,
        done_before=1700,
        campaign_status="complete",
        stopped_because="complete",
    )
    assert summarize(rows, at(20, 12)).warnings == []


def test_a_healthy_finished_night_has_no_warnings() -> None:
    s = summarize(night(17, 0, 200), at(17, 12))
    assert s.warnings == []
    assert not s.running_now
    assert s.done == 200
    assert s.nights[0].done_after - (s.nights[0].done_before or 0) == 200


def test_a_running_night_reads_as_running() -> None:
    rows = [row(at(18, 2), "started", done=200), row(at(18, 3), "progress", done=260)]
    s = summarize(rows, at(18, 3, 10))
    assert s.running_now
    assert s.done == 260
    assert s.warnings == []


def test_a_night_that_stops_reporting_is_flagged() -> None:
    rows = [row(at(18, 2), "started", done=200), row(at(18, 2, 30), "progress", done=220)]
    s = summarize(rows, at(18, 4))
    assert not s.running_now
    assert len(s.warnings) == 1
    assert "stopped reporting at 18 Nov 02:30" in s.warnings[0]


def test_a_run_stalled_for_days_reads_as_stalled_not_twice() -> None:
    rows = [row(at(18, 2), "started", done=200), row(at(18, 2, 30), "progress", done=220)]
    s = summarize(rows, at(20, 12))
    assert len(s.warnings) == 1
    assert "stopped reporting" in s.warnings[0]


def test_nights_left_comes_from_the_average_night() -> None:
    rows = [*night(16, 0, 200), *night(17, 200, 400)]
    s = summarize(rows, at(17, 12))
    assert s.reads_per_night == 200
    assert s.nights_left == 7  # (1760 - 400) / 200 = 6.8 -> 7
    assert [n.started_at for n in s.nights] == [at(17, 2), at(16, 2)]  # newest first


def test_a_bad_stop_reason_is_surfaced_and_a_routine_one_is_not() -> None:
    assert summarize(night(17, 0, 0, reason="no network"), at(17, 12)).warnings == [
        "Last run stopped early: no network."
    ]
    left = summarize(night(17, 0, 50, reason="some RTOs left for tomorrow"), at(17, 12))
    assert left.warnings == []


def test_an_idle_night_keeps_the_campaign_it_follows() -> None:
    done = night(16, 1700, 1760, reason="complete")
    done[-1] = row(
        at(16, 5),
        "ended",
        done=1760,
        done_before=1700,
        campaign_status="complete",
        stopped_because="complete",
    )
    rows = [*done, StatusRow(at(17, 2), PhoneReport(event="idle", phone_time=at(17, 2)))]
    s = summarize(rows, at(17, 12))
    assert s.last_event == "idle"
    assert s.campaign_id == "2026-11-backfill"
    assert s.campaign_status == "complete"
    assert s.nights_left is None
    assert s.next_step is not None and "vahan_from_phone" in s.next_step
    assert s.warnings == []


# --- worker events (0028): paused / resumed / waiting ---------------------------


def worker(when: dt.datetime, event: str, reason: str, battery: int | None = None) -> StatusRow:
    return StatusRow(
        when,
        PhoneReport(event=event, phone_time=when, stopped_because=reason, battery_pct=battery),
    )


def test_a_pause_shows_why_and_keeps_the_progress_before_it() -> None:
    rows = [
        row(at(18, 14), "started", done=200),
        row(at(18, 14, 10), "progress", done=230),
        worker(at(18, 14, 15), "paused", "phone in use", 54),
    ]
    s = summarize(rows, at(18, 14, 20))
    assert (s.phone_state, s.phone_state_reason) == ("paused", "phone in use")
    assert s.phone_state_since == at(18, 14, 15)
    assert s.battery_pct == 54
    assert not s.running_now
    assert s.done == 230  # the worker's report carries no campaign
    assert s.warnings == []


def test_a_pause_with_no_follow_up_means_the_worker_died() -> None:
    rows = [row(at(18, 14), "started", done=200), worker(at(18, 14, 15), "paused", "no Wi-Fi")]
    s = summarize(rows, at(18, 14, 46))
    assert len(s.warnings) == 1
    assert "Paused since 18 Nov 14:15 (no Wi-Fi) and no word since" in s.warnings[0]
    # Still one warning, not two, once a day has passed as well.
    assert len(summarize(rows, at(20, 9)).warnings) == 1


def test_resumed_reads_as_running() -> None:
    rows = [
        row(at(18, 14), "started", done=200),
        worker(at(18, 14, 15), "paused", "phone in use", 54),
        worker(at(18, 15), "resumed", "phone idle", 53),
    ]
    s = summarize(rows, at(18, 15, 5))
    assert s.running_now
    assert s.phone_state is None
    assert s.battery_pct == 53
    assert s.warnings == []


def test_waiting_is_a_state_not_an_alarm_until_a_day_passes() -> None:
    rows = [*night(17, 0, 200), worker(at(18, 9), "waiting", "battery low", 12)]
    s = summarize(rows, at(18, 12))
    assert (s.phone_state, s.phone_state_reason, s.battery_pct) == ("waiting", "battery low", 12)
    assert s.warnings == []
    assert any("No report since 18 Nov 09:00" in w for w in summarize(rows, at(19, 10)).warnings)


# --- stalls and loading (findings of 2026-12-21) ----------------------------------


def plus_zero(day: int, hour: int, at_done: int) -> list[StatusRow]:
    start = at(day, hour)
    return [
        row(start, "started", done=at_done),
        row(
            at(day, hour, 20),
            "ended",
            done=at_done,
            done_before=at_done,
            stopped_because="some RTOs left for tomorrow",
            night_started_at=start,
        ),
    ]


def test_three_runs_without_progress_is_a_stall() -> None:
    rows = [*night(16, 1000, 1756), *plus_zero(17, 9, 1756), *plus_zero(17, 10, 1756)]
    assert summarize(rows, at(17, 10, 30)).warnings == []  # two +0 runs: not yet
    rows += plus_zero(17, 11, 1756)
    (w,) = summarize(rows, at(17, 11, 30)).warnings
    assert w.startswith("Stuck at 1756/1760 since 17 Nov 09:00 (3 runs, +0)")
    assert "cron.log" in w


def test_a_stall_is_not_reported_once_the_campaign_is_complete() -> None:
    rows = [*plus_zero(17, 9, 1760), *plus_zero(17, 10, 1760), *plus_zero(17, 11, 1760)]
    rows[-1] = row(
        at(17, 11, 20),
        "ended",
        done=1760,
        done_before=1760,
        campaign_status="complete",
        stopped_because="complete",
    )
    assert summarize(rows, at(17, 12)).warnings == []


def complete_rows() -> list[StatusRow]:
    return [
        row(
            at(17, 5),
            "ended",
            done=1760,
            done_before=1700,
            campaign_status="complete",
            stopped_because="complete",
            campaign_snapshot=dt.date(2026, 11, 11),
        )
    ]


def test_a_loaded_campaign_needs_no_next_step() -> None:
    s = summarize(complete_rows(), at(17, 12), loaded=True)
    assert s.campaign_loaded is True
    assert s.next_step is None


def test_a_complete_campaign_not_yet_loaded_says_how_to_load_it() -> None:
    s = summarize(complete_rows(), at(17, 12), loaded=False)
    assert s.campaign_loaded is False
    assert s.next_step is not None and "vahan_from_phone" in s.next_step


def test_loaded_is_only_reported_for_a_complete_campaign() -> None:
    assert summarize(night(17, 0, 200), at(17, 12), loaded=True).campaign_loaded is None


# --- the routes ---------------------------------------------------------------


@pytest.fixture
def engine() -> Iterator[object]:
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng, tables=[VahanPhoneStatus.__table__])  # type: ignore[list-item]
    yield eng


def _client(engine: object, **settings: object) -> TestClient:
    make = sessionmaker(bind=engine)  # type: ignore[call-overload]

    def session() -> Iterator[Session]:
        s = make()
        try:
            yield s
        finally:
            s.close()

    app = create_app()
    app.dependency_overrides[get_session] = session
    app.dependency_overrides[get_settings] = lambda: Settings(
        env="test", _env_file=None, **settings
    )
    return TestClient(app)


BODY = {
    "event": "progress",
    "phone_time": "2026-11-18T02:10:00+05:30",
    "campaign_id": "2026-11-backfill",
    "campaign_kind": "backfill",
    "campaign_status": "running",
    "done": 240,
    "total": 1760,
    "missing": {"monthly_vehicle_category_202611_backfill.csv": 600},
}


def test_upload_route_does_not_exist_without_a_configured_key(engine: object) -> None:
    with _client(engine) as c:
        r = c.post("/api/internal/vahan/phone-report", json=BODY)
    assert r.status_code == 404


def test_upload_refuses_a_missing_or_wrong_key(engine: object) -> None:
    with _client(engine, vahan_phone_token=TOKEN) as c:
        assert c.post("/api/internal/vahan/phone-report", json=BODY).status_code == 401
        wrong = {"X-Vahan-Phone-Token": "nope"}
        assert (
            c.post("/api/internal/vahan/phone-report", json=BODY, headers=wrong).status_code == 401
        )


def test_upload_appends_one_row(engine: object) -> None:
    with _client(engine, vahan_phone_token=TOKEN) as c:
        r = c.post(
            "/api/internal/vahan/phone-report",
            json=BODY,
            headers={"X-Vahan-Phone-Token": TOKEN},
        )
    assert r.status_code == 204
    with Session(engine) as s:  # type: ignore[call-overload]
        rows = s.execute(select(VahanPhoneStatus)).scalars().all()
    assert len(rows) == 1
    assert rows[0].done == 240
    assert rows[0].missing == {"monthly_vehicle_category_202611_backfill.csv": 600}


def test_upload_rejects_an_unknown_event(engine: object) -> None:
    with _client(engine, vahan_phone_token=TOKEN) as c:
        r = c.post(
            "/api/internal/vahan/phone-report",
            json={**BODY, "event": "drop table"},
            headers={"X-Vahan-Phone-Token": TOKEN},
        )
    assert r.status_code == 422


def test_reading_progress_needs_the_console_login(engine: object) -> None:
    console = {
        "console_secret_key": "s" * 32,
        "console_password_hash": hash_password("pw"),
    }
    with _client(engine, vahan_phone_token=TOKEN, **console) as c:
        assert c.get("/api/internal/vahan/phone-status").status_code == 401
        # ...and the phone's key is not a console login.
        phone = {"X-Vahan-Phone-Token": TOKEN}
        assert c.get("/api/internal/vahan/phone-status", headers=phone).status_code == 401


def test_console_reads_back_what_the_phone_sent(engine: object) -> None:
    with _client(engine, vahan_phone_token=TOKEN, console_auth_disabled=True) as c:
        c.post(
            "/api/internal/vahan/phone-report",
            json=BODY,
            headers={"X-Vahan-Phone-Token": TOKEN},
        )
        r = c.get("/api/internal/vahan/phone-status")
    assert r.status_code == 200
    out = r.json()
    assert out["never_reported"] is False
    assert out["done"] == 240
    assert out["total"] == 1760
    assert out["last_event"] == "progress"


def test_a_worker_event_with_battery_is_stored(engine: object) -> None:
    paused = {
        "event": "paused",
        "phone_time": "2026-11-18T14:15:00+05:30",
        "stopped_because": "phone in use",
        "battery_pct": 54,
    }
    with _client(engine, vahan_phone_token=TOKEN) as c:
        key = {"X-Vahan-Phone-Token": TOKEN}
        assert (
            c.post("/api/internal/vahan/phone-report", json=paused, headers=key).status_code == 204
        )
        bad = {**paused, "battery_pct": 140}
        assert c.post("/api/internal/vahan/phone-report", json=bad, headers=key).status_code == 422
    with Session(engine) as s:  # type: ignore[call-overload]
        (stored,) = s.execute(select(VahanPhoneStatus)).scalars().all()
    assert (stored.event, stored.battery_pct, stored.stopped_because) == (
        "paused",
        54,
        "phone in use",
    )


def test_console_shows_the_pause_and_the_progress_made_before_it(engine: object) -> None:
    """load() must fetch the newest campaign row too: the pause carries none."""
    paused = {
        "event": "paused",
        "phone_time": "2026-11-18T14:15:00+05:30",
        "stopped_because": "phone in use",
        "battery_pct": 54,
    }
    with _client(engine, vahan_phone_token=TOKEN, console_auth_disabled=True) as c:
        key = {"X-Vahan-Phone-Token": TOKEN}
        c.post("/api/internal/vahan/phone-report", json=BODY, headers=key)
        c.post("/api/internal/vahan/phone-report", json=paused, headers=key)
        out = c.get("/api/internal/vahan/phone-status").json()
    assert out["last_event"] == "paused"
    assert (out["phone_state"], out["phone_state_reason"]) == ("paused", "phone in use")
    assert out["battery_pct"] == 54
    assert (out["campaign_id"], out["done"]) == ("2026-11-backfill", 240)


def test_console_checks_the_database_for_a_complete_campaign(engine: object) -> None:
    from sqlalchemy import text

    # The real table's checks are Postgres-only (EXTRACT); the lookup reads
    # just id and snapshot_date, so a stand-in with those two is enough here.
    with engine.begin() as conn:  # type: ignore[attr-defined]
        conn.execute(
            text(
                "CREATE TABLE vahan_monthly_registrations "
                "(id INTEGER PRIMARY KEY, snapshot_date DATE NOT NULL)"
            )
        )
    done = {
        **BODY,
        "event": "ended",
        "campaign_status": "complete",
        "done": 1760,
        "done_before": 1700,
        "stopped_because": "complete",
        "campaign_snapshot": "2026-11-11",
    }
    with _client(engine, vahan_phone_token=TOKEN, console_auth_disabled=True) as c:
        key = {"X-Vahan-Phone-Token": TOKEN}
        c.post("/api/internal/vahan/phone-report", json=done, headers=key)
        before = c.get("/api/internal/vahan/phone-status").json()
        with engine.begin() as conn:  # type: ignore[attr-defined]
            conn.execute(text("INSERT INTO vahan_monthly_registrations VALUES (1, '2026-11-11')"))
        after = c.get("/api/internal/vahan/phone-status").json()
    assert (before["campaign_loaded"], before["next_step"] is not None) == (False, True)
    assert (after["campaign_loaded"], after["next_step"]) == (True, None)
