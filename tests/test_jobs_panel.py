"""Jobs panel (CONSOLE_UPDATE_PLAN Step 4): job states, freshness, transfer.

Worth pinning: the query never touches the run archives (a careless select of
12 rows cost ~40 MB of Neon's 5 GB on 2026-12-21); a job that missed last
week is flagged, a job new this week is not; "succeeded" is not "fresh"
(CEA, Pulse); and the panel is behind the console login.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings, get_settings
from app.db import get_session
from app.domain.refresh import status
from app.domain.refresh.status import (
    JOBS,
    JobEvent,
    SourceCount,
    enabled_jobs,
    fold_freshness,
    fold_job,
    job_events_query,
    load_job_events,
)
from app.main import create_app
from app.models.base import Base
from app.models.data_refresh import DataRefreshEvent

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
STATIONS = next(j for j in JOBS if j.job == "stations_weekly")
SMOKE = next(j for j in JOBS if j.job == "vahan_smoke")


def ist(month: int, day: int, hour: int = 12, minute: int = 0) -> dt.datetime:
    return dt.datetime(2026, month, day, hour, minute, tzinfo=IST)


#: Wednesday 23 Dec 2026, noon IST: the current weekly period began Sun 20 Dec 03:00.
NOW = ist(12, 23)


def ev(period: str, attempt: int, outcome: str, when: dt.datetime, reason: str | None = None):
    return JobEvent("stations_weekly", period, attempt, outcome, when, reason)


def week(period: str, when: dt.datetime) -> list[JobEvent]:
    """A clean weekly run: started, then success a few minutes later."""
    return [
        ev(period, 1, "started", when),
        ev(period, 1, "success", when + dt.timedelta(minutes=4)),
    ]


# --- transfer: never the archive, never the whole payload -----------------------


def test_the_query_never_reads_the_archive_or_the_whole_payload() -> None:
    sql = str(
        job_events_query(NOW).compile(
            dialect=postgresql.dialect(),  # type: ignore[no-untyped-call]
            compile_kwargs={"literal_binds": True},
        )
    )
    assert "archive" not in sql
    assert "->>" in sql  # only small keys, extracted server-side
    select_list = sql.split("FROM")[0]
    assert "data_refresh_events.payload," not in select_list
    assert not select_list.rstrip().endswith("data_refresh_events.payload")


@pytest.fixture
def engine() -> Iterator[object]:
    eng = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(eng, tables=[DataRefreshEvent.__table__])  # type: ignore[list-item]
    yield eng


def test_events_load_with_their_failure_reason(engine: object) -> None:
    with Session(engine) as s:  # type: ignore[call-overload]
        s.add_all(
            [
                DataRefreshEvent(
                    job="stations_weekly",
                    period="2026-12-20",
                    attempt=1,
                    outcome="failed",
                    observed_at=ist(12, 20, 3, 30),
                    payload={"outcome": "failed", "reason": "timeout", "manifest": {"x": 1}},
                    archive=b"zip" * 1000,
                ),
                DataRefreshEvent(
                    job="cea_ev_weekly",
                    period="2026-12-20",
                    attempt=1,
                    outcome="failed",
                    observed_at=ist(12, 20, 3, 40),
                    payload={"outcome": "failed", "returncode": 2},
                ),
            ]
        )
        s.commit()
        events = load_job_events(s, NOW)
    assert [(e.job, e.reason) for e in events] == [
        ("stations_weekly", "timeout"),
        ("cea_ev_weekly", "exit code 2"),
    ]


# --- job states -------------------------------------------------------------------


def test_a_successful_week_is_ok_and_next_due_next_sunday() -> None:
    j = fold_job(
        STATIONS,
        [*week("2026-12-13", ist(12, 13, 3)), *week("2026-12-20", ist(12, 20, 3))],
        NOW,
        True,
    )
    assert j.state == "ok"
    assert j.period == "2026-12-20"
    assert j.next_due_at == ist(12, 27, 3)
    assert j.last_success_period == "2026-12-20"
    assert not j.missed_last_period


def test_a_failure_with_attempts_left_is_retrying_an_hour_later() -> None:
    events = [
        *week("2026-12-13", ist(12, 13, 3)),
        ev("2026-12-20", 1, "started", ist(12, 23, 10)),
        ev("2026-12-20", 1, "failed", ist(12, 23, 10, 20), "timeout"),
    ]
    j = fold_job(STATIONS, events, NOW, True)
    assert j.state == "retrying"
    assert j.attempts_this_period == 1
    assert j.next_due_at == ist(12, 23, 11, 20)
    assert (j.last_failure_reason, j.last_failure_at) == ("timeout", ist(12, 23, 10, 20))


def test_three_failures_is_failed_until_next_week() -> None:
    events = [*week("2026-12-13", ist(12, 13, 3))]
    for n in (1, 2, 3):
        events += [
            ev("2026-12-20", n, "started", ist(12, 20, 3 + n)),
            ev("2026-12-20", n, "failed", ist(12, 20, 3 + n, 5), "missing_manifest"),
        ]
    j = fold_job(STATIONS, events, NOW, True)
    assert j.state == "failed"
    assert j.next_due_at == ist(12, 27, 3)


def test_a_recent_start_is_running_and_an_old_one_was_interrupted() -> None:
    base = week("2026-12-13", ist(12, 13, 3))
    running = fold_job(
        STATIONS, [*base, ev("2026-12-20", 1, "started", ist(12, 23, 11))], NOW, True
    )
    assert running.state == "running"
    stuck = fold_job(STATIONS, [*base, ev("2026-12-20", 1, "started", ist(12, 23, 2))], NOW, True)
    assert stuck.state == "retrying"  # the Space slept mid-run; the worker tries again


def test_nothing_yet_this_week_is_due_then_late() -> None:
    last_week = week("2026-12-13", ist(12, 13, 3))
    assert fold_job(STATIONS, last_week, ist(12, 20, 5), True).state == "due"
    late = fold_job(STATIONS, last_week, NOW, True)
    assert late.state == "late"
    assert late.next_due_at == ist(12, 20, 3)
    assert not late.missed_last_period  # last week did succeed


def test_a_week_without_success_is_missed_but_a_brand_new_job_is_not() -> None:
    old = week("2026-12-06", ist(12, 6, 3))
    j = fold_job(STATIONS, [*old, *week("2026-12-20", ist(12, 20, 3))], NOW, True)
    assert j.state == "ok"
    assert j.missed_last_period  # nothing at all in the week of 13 Dec
    new = fold_job(STATIONS, week("2026-12-20", ist(12, 20, 3)), NOW, True)
    assert not new.missed_last_period


def test_a_switched_off_job_is_off_and_never_missed() -> None:
    j = fold_job(STATIONS, week("2026-12-06", ist(12, 6, 3)), NOW, False)
    assert (j.state, j.next_due_at, j.missed_last_period) == ("off", None, False)


def test_no_runs_in_the_window_reads_never() -> None:
    assert fold_job(STATIONS, [], NOW, True).state == "never"


def test_the_smoke_test_period_carries_a_revision_suffix() -> None:
    events = [
        JobEvent("vahan_smoke", "2026-12-v1", 1, "started", ist(12, 1, 4)),
        JobEvent("vahan_smoke", "2026-12-v1", 1, "success", ist(12, 1, 4, 20)),
    ]
    j = fold_job(SMOKE, events, NOW, True)
    assert (j.state, j.period) == ("ok", "2026-12")


def test_switches_follow_the_workers_defaults() -> None:
    assert enabled_jobs({}) == {
        "stations_weekly": True,
        "cea_ev_weekly": True,
        "vahan_smoke": False,
        "vahan_monthly": False,
    }
    flipped = enabled_jobs({"CEA_EV_ENABLED": "false", "VAHAN_SERVER_SMOKE": "TRUE"})
    assert (flipped["cea_ev_weekly"], flipped["vahan_smoke"]) == (False, True)


# --- freshness: succeeded is not fresh ---------------------------------------------


def by_key(counts: list[SourceCount]) -> dict[str, status.SourceFreshness]:
    return {s.key: s for s in fold_freshness(counts, NOW)}


def test_weekly_feeds_are_fresh_within_cadence_plus_grace() -> None:
    s = by_key(
        [
            SourceCount("open_charge_map", 284, ist(12, 19)),
        ]
    )["open_charge_map"]
    assert (s.state, s.age_days, s.cadence_days) == ("fresh", 4, 7)
    late = by_key([SourceCount("open_charge_map", 284, ist(12, 9))])["open_charge_map"]
    assert late.state == "stale"  # 14 days > 7 + 3


def test_paused_operator_feeds_have_no_schedule() -> None:
    s = by_key([SourceCount("goec", 284, ist(12, 19)), SourceCount("zeon", 542, ist(12, 9))])
    for key in ("goec", "zeon"):
        assert s[key].cadence_days is None
        assert s[key].note.startswith("Paused")


def test_dead_and_unscheduled_sources_say_so_whatever_their_age() -> None:
    s = by_key(
        [
            SourceCount("pulse", 400, ist(9, 29)),
            SourceCount("tata_power", 300, ist(9, 29)),
            SourceCount("network", 10_138, ist(9, 30)),
        ]
    )
    assert s["pulse"].state == "dead"
    assert "disabled" in s["pulse"].note
    assert s["tata_power"].state == "no schedule"
    assert s["network"].state == "no schedule"


def test_cea_is_judged_by_its_newest_report_not_by_the_job() -> None:
    s = by_key([SourceCount("cea", 120, ist(10, 3), dt.date(2026, 1, 1))])
    assert s["cea"].state == "stale"  # Jan 2026 is ~11 months old at 23 Dec
    assert s["cea"].newest_item == dt.date(2026, 1, 1)


def test_vahan_is_judged_by_snapshot_date() -> None:
    s = by_key(
        [
            SourceCount("vahan_monthly", 90_000, ist(12, 21), dt.date(2026, 11, 11)),
            SourceCount("vahan_yearly", 5_000, ist(8, 18), dt.date(2026, 8, 18)),
        ]
    )
    assert s["vahan_monthly"].state == "fresh"  # 42 days <= 45 + 3
    assert s["vahan_yearly"].state == "stale"


def test_empty_and_missing_sources_read_never() -> None:
    s = by_key([SourceCount("live_status", 0, None)])
    assert s["live_status"].state == "never"
    assert s["open_charge_map"].state == "never"  # no row at all


def test_an_undescribed_feed_still_shows() -> None:
    s = by_key([SourceCount("openstreetmap", 12, ist(9, 30))])
    assert s["openstreetmap"].state == "no schedule"


# --- the route ---------------------------------------------------------------------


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


def test_the_panel_needs_the_console_login(engine: object) -> None:
    from app.auth import hash_password

    login = {"console_secret_key": "s" * 32, "console_password_hash": hash_password("pw")}
    with _client(engine, **login) as c:
        assert c.get("/api/internal/jobs").status_code == 401


def test_the_route_returns_jobs_and_sources(
    engine: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The source tables need PostGIS; their one-aggregate-each query is not
    # what this test is about.
    monkeypatch.setattr(
        status, "load_source_counts", lambda session: [SourceCount("open_charge_map", 284, NOW)]
    )
    with _client(engine, console_auth_disabled=True) as c:
        r = c.get("/api/internal/jobs")
    assert r.status_code == 200
    out = r.json()
    assert [j["job"] for j in out["jobs"]] == [j.job for j in JOBS]
    assert all(j["max_attempts"] == 3 for j in out["jobs"])
    ocm = next(s for s in out["sources"] if s["key"] == "open_charge_map")
    assert (ocm["state"], ocm["rows"]) == ("fresh", 284)
