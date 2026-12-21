"""The rough Neon transfer meter (CONSOLE_UPDATE_PLAN Step 6, owner's call 2026-12-21).

Pinned: the size estimate (sampling, framing, NULLs); a failed write keeps the
count; the meter's own write is never counted; a meter can never break a query;
it stays off on SQLite, under pytest and when switched off; the month's
projection and warning; and the panel is behind the console login.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings, get_settings
from app.db import get_session
from app.main import create_app
from app.metering import db_transfer as m
from app.metering.db_transfer import (
    CAP_BYTES,
    PER_COLUMN,
    PER_QUERY,
    PER_ROW,
    PER_VALUE,
    SAMPLE_ROWS,
    Sample,
    SourceUse,
    TransferMeter,
    estimate_result_bytes,
    fold_month,
    host_kind,
    process_label,
    write_sample,
)
from app.models.base import Base
from app.models.db_transfer import DbTransferSample

NOW = dt.datetime(2026, 12, 21, 12, tzinfo=dt.UTC)
GB = 1_000_000_000


class FakeResult:
    def __init__(self, rows: list[list[bytes | None]]) -> None:
        self._rows = rows

    @property
    def ntuples(self) -> int:
        return len(self._rows)

    @property
    def nfields(self) -> int:
        return len(self._rows[0]) if self._rows else 2

    def get_value(self, row_number: int, column_number: int) -> bytes | None:
        return self._rows[row_number][column_number]


# --- the estimate ---------------------------------------------------------------


def test_a_small_result_is_measured_exactly_plus_framing() -> None:
    rows, nbytes = estimate_result_bytes(FakeResult([[b"abc", None], [b"defgh", b"1"]]))
    framing = PER_QUERY + 2 * PER_COLUMN + 2 * (PER_ROW + 2 * PER_VALUE)
    assert (rows, nbytes) == (2, framing + 9)


def test_a_big_result_is_sampled_and_extrapolated() -> None:
    big = FakeResult([[b"x" * 100] for _ in range(SAMPLE_ROWS * 10)])
    rows, nbytes = estimate_result_bytes(big)
    framing = PER_QUERY + PER_COLUMN + rows * (PER_ROW + PER_VALUE)
    assert (rows, nbytes) == (SAMPLE_ROWS * 10, framing + 100 * SAMPLE_ROWS * 10)


def test_no_result_or_no_rows_costs_only_the_framing() -> None:
    assert estimate_result_bytes(None) == (0, PER_QUERY)  # an INSERT without RETURNING
    assert estimate_result_bytes(FakeResult([])) == (0, PER_QUERY + 2 * PER_COLUMN)


def test_a_multi_megabyte_archive_counts_as_megabytes() -> None:
    _, nbytes = estimate_result_bytes(FakeResult([[b"1", b"z" * 4_000_000]]))
    assert nbytes > 4_000_000


# --- counting and flushing ----------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> dt.datetime:
        return self.now


def test_a_flush_is_due_after_ten_minutes_and_writes_one_sample() -> None:
    clock, written = Clock(), []
    meter = TransferMeter(written.append, clock=clock)
    assert meter.record(3, 300) is False
    clock.now += dt.timedelta(minutes=11)
    assert meter.record(1, 100) is True
    assert meter.flush()
    assert written == [Sample(NOW, clock.now, 2, 4, 400)]
    assert meter.flush() and len(written) == 1  # nothing pending: nothing written


def test_a_failed_write_keeps_the_count_for_next_time() -> None:
    clock, written = Clock(), []
    fail = True

    def write(s: Sample) -> None:
        if fail:
            raise OSError("database asleep")
        written.append(s)

    meter = TransferMeter(write, clock=clock)
    meter.record(1, 100)
    assert meter.flush() is False
    meter.record(1, 50)
    fail = False
    assert meter.flush()
    assert (written[0].queries, written[0].bytes_est) == (2, 150)


# --- the hook on an engine -----------------------------------------------------------


def test_the_meter_is_off_on_sqlite_under_pytest_and_when_switched_off() -> None:
    lite = create_engine("sqlite://")
    pg = create_engine("postgresql+psycopg://u@localhost/x")
    assert m.install(lite, argv=["/usr/local/bin/uvicorn"], environ={}) is None
    assert m.install(pg, argv=["/venv/bin/pytest"], environ={}) is None
    assert m.install(pg, argv=["uvicorn"], environ={"DB_TRANSFER_METER": "off"}) is None


@pytest.fixture
def pg_meter(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Any, TransferMeter]]:
    monkeypatch.setattr(m.atexit, "register", lambda fn: fn)  # no flush at pytest's exit
    engine = create_engine("postgresql+psycopg://u@localhost/x")
    meter = m.install(engine, argv=["/usr/local/bin/uvicorn"], environ={"SPACE_ID": "x"})
    assert meter is not None
    yield engine, meter


def fire(engine: Any, cursor: Any) -> None:
    engine.dispatch.after_cursor_execute(None, cursor, "SELECT 1", {}, None, False)


def test_every_result_is_counted_but_the_meters_own_write_is_not(pg_meter: Any) -> None:
    engine, meter = pg_meter

    class Cursor:
        pgresult = FakeResult([[b"abc"]])

    fire(engine, Cursor())
    with m._quiet():
        fire(engine, Cursor())  # what the flusher's own INSERT looks like
    sample = meter.take()
    assert sample is not None and sample.queries == 1


def test_a_new_connection_is_counted_as_bytes_not_as_a_query(pg_meter: Any) -> None:
    engine, meter = pg_meter
    # A pool event; call only the meter's listener (the dialect's own one needs
    # a real connection).
    (ours,) = [fn for fn in engine.pool.dispatch.connect if fn.__name__ == "_connect"]
    ours(None, None)
    sample = meter.take()
    assert sample is not None
    assert (sample.queries, sample.bytes_est) == (0, m.PER_CONNECT)


def test_a_broken_result_never_breaks_the_query(pg_meter: Any) -> None:
    engine, meter = pg_meter

    class Broken:
        @property
        def pgresult(self) -> Any:
            raise RuntimeError("boom")

    fire(engine, Broken())  # must not raise
    assert meter.take() is None


def test_labels() -> None:
    assert process_label(["/usr/local/bin/uvicorn"]) == "uvicorn"
    assert process_label(["/app/workers/data_refresh.py"]) == "workers.data_refresh"
    assert process_label([r"D:\app\scripts\ingest_vahan.py"]) == "scripts.ingest_vahan"
    assert process_label([]) == "python"
    assert (host_kind({"SPACE_ID": "talk-to/nitara"}), host_kind({})) == ("space", "elsewhere")


# --- the month ------------------------------------------------------------------------


def use(gb: float, queries: int = 10, process: str = "uvicorn") -> SourceUse:
    return SourceUse("space", process, int(gb * GB), queries)


def test_no_rows_ever_reads_no_data() -> None:
    month = fold_month([], NOW, None)
    assert (month.state, month.counted_since, month.projected_bytes) == ("no data", None, None)


def test_a_full_month_projects_from_its_rate() -> None:
    # 20 days counted, 1 GB used: about 1.55 GB for a 31-day month.
    month = fold_month([use(1.0)], NOW, dt.datetime(2026, 11, 1, tzinfo=dt.UTC))
    assert month.counted_since == dt.datetime(2026, 12, 1, tzinfo=dt.UTC)
    assert month.state == "ok"
    assert month.projected_bytes is not None
    assert 1.5 * GB < month.projected_bytes < 1.6 * GB


def test_a_fast_burn_warns_before_the_cap_is_reached() -> None:
    month = fold_month([use(2.5)], NOW, dt.datetime(2026, 12, 1, tzinfo=dt.UTC))
    assert month.share == 2.5 * GB / CAP_BYTES  # 50% used...
    assert month.state == "warn"  # ...but on course for ~3.9 GB, past 70%


def test_a_meter_started_mid_month_projects_from_when_it_started() -> None:
    started = NOW - dt.timedelta(days=2)
    month = fold_month([use(0.2)], NOW, started)
    assert month.counted_since == started
    assert month.projected_bytes == pytest.approx(0.1 * GB * 31, rel=1e-6)


def test_less_than_a_day_counted_is_too_early_to_project() -> None:
    month = fold_month([use(0.01)], NOW, NOW - dt.timedelta(hours=3))
    assert month.projected_bytes is None and month.state == "ok"


def test_sources_are_listed_biggest_first() -> None:
    month = fold_month(
        [use(0.1, process="a"), use(0.3, process="b")], NOW, NOW - dt.timedelta(days=5)
    )
    assert [s.process for s in month.by_source] == ["b", "a"]


# --- the table and the route ---------------------------------------------------------


@pytest.fixture
def db() -> Iterator[sessionmaker[Session]]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine, tables=[DbTransferSample.__table__])  # type: ignore[list-item]
    yield sessionmaker(bind=engine)
    engine.dispose()


def test_samples_are_written_and_summed_by_process(db: sessionmaker[Session]) -> None:
    engine = db.kw["bind"]
    day = dt.timedelta(days=1)
    write_sample(engine, "space", "uvicorn", Sample(NOW - 3 * day, NOW - 3 * day, 5, 50, 1000))
    write_sample(engine, "space", "uvicorn", Sample(NOW - day, NOW - day, 5, 50, 2000))
    write_sample(engine, "elsewhere", "scripts.ingest_vahan", Sample(NOW - day, NOW, 1, 9, 500))
    old = NOW - 40 * day  # last month: not in this month's sum
    write_sample(engine, "space", "uvicorn", Sample(old, old, 1, 1, 9999))
    with db() as s:
        assert len(s.scalars(select(DbTransferSample)).all()) == 4
        month = m.load_month(s, NOW)
    assert month.bytes_est == 3500
    assert [(x.process, x.bytes_est) for x in month.by_source] == [
        ("uvicorn", 3000),
        ("scripts.ingest_vahan", 500),
    ]
    assert month.counted_since == dt.datetime(2026, 12, 1, tzinfo=dt.UTC)


def _client(db: sessionmaker[Session], **settings: object) -> TestClient:
    def session() -> Iterator[Session]:
        s = db()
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


def test_the_route_needs_the_console_login(db: sessionmaker[Session]) -> None:
    from app.auth import hash_password

    login = {"console_secret_key": "s" * 32, "console_password_hash": hash_password("pw")}
    with _client(db, **login) as c:
        assert c.get("/api/internal/db-transfer").status_code == 401


def test_the_route_reports_the_month(db: sessionmaker[Session]) -> None:
    with _client(db, console_auth_disabled=True) as c:
        r = c.get("/api/internal/db-transfer")
    assert r.status_code == 200
    out = r.json()
    assert (out["state"], out["cap_bytes"], out["warn_share"]) == ("no data", CAP_BYTES, 0.7)
