"""The phone runner's plan: which campaign runs tonight, and how far along it is."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from scripts import vahan_phone_runner
from scripts.vahan_phone_runner import (
    Campaign,
    Job,
    job_missing,
    plan_campaign,
    progress,
)

REFS = [("KL", "A - KL1"), ("KL", "B - KL2"), ("TN", "C - TN1")]


def done(c: Campaign) -> Campaign:
    c.status = "complete"
    return c


def test_first_run_is_the_backfill_of_four_years() -> None:
    c = plan_campaign(dt.date(2026, 11, 12), [])
    assert c is not None
    assert c.kind == "backfill"
    assert c.id == "2026-11-backfill"
    assert c.snapshot_date == "2026-11-12"
    assert [j.mode for j in c.jobs] == ["vehicle_category", "maker", "yearly"]
    assert all(j.years == ["2023", "2024", "2025", "2026"] for j in c.jobs)


def test_a_running_campaign_is_continued_even_into_the_next_month() -> None:
    backfill = plan_campaign(dt.date(2026, 11, 12), [])
    assert backfill is not None
    assert plan_campaign(dt.date(2026, 12, 2), [backfill]) is backfill


def test_backfill_month_gets_no_second_campaign() -> None:
    backfill = done(plan_campaign(dt.date(2026, 11, 12), []))  # type: ignore[arg-type]
    assert plan_campaign(dt.date(2026, 11, 25), [backfill]) is None


def test_monthly_campaign_reads_the_year_of_the_month_just_ended() -> None:
    backfill = done(plan_campaign(dt.date(2026, 11, 12), []))  # type: ignore[arg-type]
    c = plan_campaign(dt.date(2026, 12, 1), [backfill])
    assert c is not None
    assert c.kind == "monthly" and c.id == "2026-12"
    assert [(j.mode, j.years) for j in c.jobs] == [
        ("vehicle_category", ["2026"]),
        ("maker", ["2026"]),
    ]


def test_january_reads_last_year_never_the_empty_new_one() -> None:
    # An empty new year would read as a VAHAN block (empty streak).
    backfill = done(plan_campaign(dt.date(2026, 11, 12), []))  # type: ignore[arg-type]
    c = plan_campaign(dt.date(2027, 1, 1), [backfill])
    assert c is not None
    monthly = [j for j in c.jobs if j.mode != "yearly"]
    assert all(j.years == ["2026"] for j in monthly)
    yearly = [j for j in c.jobs if j.mode == "yearly"]
    assert yearly and yearly[0].years == ["2023", "2024", "2025", "2026"]


def test_yearly_table_only_in_quarter_months() -> None:
    backfill = done(plan_campaign(dt.date(2026, 11, 12), []))  # type: ignore[arg-type]
    for month, expect in ((2, False), (4, True), (7, True), (8, False), (10, True)):
        c = plan_campaign(dt.date(2027, month, 1), [backfill])
        assert c is not None
        assert any(j.mode == "yearly" for j in c.jobs) is expect, month


def test_completed_monthly_campaign_means_idle() -> None:
    backfill = done(plan_campaign(dt.date(2026, 11, 12), []))  # type: ignore[arg-type]
    dec = done(plan_campaign(dt.date(2026, 12, 1), [backfill]))  # type: ignore[arg-type]
    assert plan_campaign(dt.date(2026, 12, 20), [backfill, dec]) is None


def test_campaign_round_trips_through_json() -> None:
    c = plan_campaign(dt.date(2026, 11, 12), [])
    assert c is not None
    again = Campaign.from_json(c.to_json())
    assert again == c


def write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def test_unjournaled_rows_do_not_count_as_done(tmp_path: Path) -> None:
    job = Job("yearly", ["2025"], "scrape.csv")
    write(
        tmp_path / "scrape.csv",
        "state_code,rto,period,fuel,vehicle_class,count\n"
        "KL,A - KL1,2025,PURE EV,TOTAL,5\n"
        "KL,B - KL2,2025,PURE EV,TOTAL,7\n",
    )
    write(tmp_path / "scrape.csv.done", "A - KL1\t2025\n")  # B was cut short
    missing = job_missing(job, tmp_path, REFS, ["KL"])
    assert missing == [("KL", "B - KL2", "2025")]


def test_monthly_rows_key_on_the_year_of_the_month(tmp_path: Path) -> None:
    job = Job("vehicle_category", ["2025"], "m.csv")
    write(
        tmp_path / "m.csv",
        "state_code,rto,month,breakdown,label,fuel_scope,count\n"
        "KL,A - KL1,2025-03-01,vehicle_category,LMV,x,5\n",
    )
    write(tmp_path / "m.csv.done", "A - KL1\t2025\n")
    assert job_missing(job, tmp_path, REFS, ["KL"]) == [("KL", "B - KL2", "2025")]


MAKER_HEAD = "state_code,rto,month,breakdown,label,fuel_scope,count\n"


@pytest.mark.parametrize("journal", ["KL:ALL\t2025\n", "ALL\t2025\n"])
def test_a_state_wide_key_counts_only_its_own_state(tmp_path: Path, journal: str) -> None:
    # 2026-12-21: KL's maker years journaled as a bare "ALL" hid TN's.
    job = Job("maker", ["2025"], "mk.csv")
    write(tmp_path / "mk.csv", MAKER_HEAD + "KL,ALL,2025-01-01,maker,ATHER,x,40\n")
    write(tmp_path / "mk.csv.done", journal)
    assert job_missing(job, tmp_path, REFS, ["KL", "TN"]) == [("TN", "ALL", "2025")]


def test_missing_csv_means_everything_missing(tmp_path: Path) -> None:
    maker = Job("maker", ["2025", "2026"], "maker.csv")
    assert len(job_missing(maker, tmp_path, REFS, ["KL", "TN"])) == 4


def test_progress_counts_reads_across_jobs(tmp_path: Path) -> None:
    c = Campaign(
        id="x",
        kind="backfill",
        month="2026-11",
        snapshot_date="2026-11-12",
        jobs=[Job("yearly", ["2025"], "y.csv"), Job("maker", ["2025"], "mk.csv")],
    )
    write(
        tmp_path / "y.csv",
        "state_code,rto,period,fuel,vehicle_class,count\nKL,A - KL1,2025,PURE EV,TOTAL,5\n",
    )
    write(tmp_path / "y.csv.done", "A - KL1\t2025\n")
    done_n, total, per_job = progress(c, tmp_path, REFS)
    # yearly: 3 RTOs x 1 year; maker: 2 states x 1 year
    assert (done_n, total) == (1, 5)
    assert per_job == {"y.csv": 2, "mk.csv": 2}


# --- progress reports to the console -------------------------------------------


class _Night:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def log(self, message: str) -> None:
        self.lines.append(message)


def test_no_status_config_means_no_report(tmp_path: Path) -> None:
    from scripts.vahan_phone_runner import StatusReporter

    reporter = StatusReporter(_Night(), config=tmp_path / "absent")  # type: ignore[arg-type]
    assert reporter.send("idle") is False


def test_a_report_carries_the_key_and_the_campaign(tmp_path: Path, monkeypatch: Any) -> None:
    import json
    import urllib.request

    from scripts.vahan_phone_runner import StatusReporter

    config = tmp_path / ".vahan-status"
    config.write_text("URL=https://example.test/report\nTOKEN=k3y\n", encoding="utf-8")
    sent: list[urllib.request.Request] = []

    class Response:
        status = 204

        def __enter__(self) -> Response:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

    def fake_urlopen(request: urllib.request.Request, timeout: float) -> Response:
        sent.append(request)
        return Response()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    campaign = plan_campaign(dt.date(2026, 11, 12), [])
    assert campaign is not None
    started = dt.datetime(2026, 11, 18, 2, 0, tzinfo=dt.UTC)
    reporter = StatusReporter(_Night(), config=config)  # type: ignore[arg-type]
    ok = reporter.send(
        "ended", campaign, 300, 1760, {"a.csv": 5}, done_before=26, night_started_at=started
    )

    assert ok
    (request,) = sent
    assert request.full_url == "https://example.test/report"
    assert request.get_header("X-vahan-phone-token") == "k3y"
    body = json.loads(request.data)  # type: ignore[arg-type]
    assert body["event"] == "ended"
    assert body["campaign_id"] == "2026-11-backfill"
    assert body["campaign_status"] == "running"
    assert body["campaign_snapshot"] == "2026-11-12"  # its rows' key once loaded
    assert (body["done"], body["total"], body["done_before"]) == (300, 1760, 26)
    assert body["missing"] == {"a.csv": 5}
    assert body["night_started_at"] == "2026-11-18T02:00:00+00:00"


def test_a_failed_report_is_logged_not_raised(tmp_path: Path, monkeypatch: Any) -> None:
    import urllib.request

    from scripts.vahan_phone_runner import StatusReporter

    config = tmp_path / ".vahan-status"
    config.write_text("URL=https://example.test/report\nTOKEN=k3y\n", encoding="utf-8")

    def down(request: object, timeout: float) -> None:
        raise OSError("network is down")

    monkeypatch.setattr(urllib.request, "urlopen", down)
    night = _Night()
    assert StatusReporter(night, config=config).send("idle") is False  # type: ignore[arg-type]
    assert any("progress report failed" in line for line in night.lines)


def test_parse_until_accepts_clock_time_and_hours_from_now() -> None:
    now = dt.datetime(2026, 12, 19, 23, 50)
    assert vahan_phone_runner.parse_until("06:00", now) == dt.datetime(2026, 12, 19, 6, 0)
    # The idle-time worker starts runs at any hour; +Nh must not wrap at midnight.
    assert vahan_phone_runner.parse_until("+12h", now) == dt.datetime(2026, 12, 20, 11, 50)


def test_stop_file_ends_the_run_like_a_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stop = tmp_path / ".vahan-stop"
    monkeypatch.setattr(vahan_phone_runner, "STOP_FILE", stop)
    night = vahan_phone_runner.Night(tmp_path, dt.datetime.now() + dt.timedelta(hours=5))
    assert night.seconds_left() > 3600
    stop.touch()
    assert night.seconds_left() == 0
    monkeypatch.setattr(night, "network_ok", lambda: False)
    assert night.wait_for_network() is False  # returns at once, never sleeps 5 min


# --- worker state changes (scripts/phone/worker.sh -> --report) -------------------


class _Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def send(self, event: str, *args: Any, **extra: Any) -> bool:
        self.calls.append((event, extra))
        return True


def test_a_worker_event_carries_its_reason_and_battery() -> None:
    from scripts.vahan_phone_runner import send_worker_event

    r = _Recorder()
    assert send_worker_event(r, "paused", "phone in use", 54)  # type: ignore[arg-type]
    assert r.calls == [("paused", {"stopped_because": "phone in use", "battery_pct": 54})]


def test_a_bad_battery_reading_is_dropped_not_sent() -> None:
    from scripts.vahan_phone_runner import send_worker_event

    r = _Recorder()
    send_worker_event(r, "waiting", "battery low", 140)  # type: ignore[arg-type]
    send_worker_event(r, "resumed", "", None)  # type: ignore[arg-type]
    assert r.calls[0][1]["battery_pct"] is None
    assert r.calls[1][1] == {"stopped_because": None, "battery_pct": None}


def test_only_worker_events_can_be_sent_this_way() -> None:
    from scripts.vahan_phone_runner import send_worker_event

    with pytest.raises(ValueError):
        send_worker_event(_Recorder(), "ended", None, None)  # type: ignore[arg-type]
