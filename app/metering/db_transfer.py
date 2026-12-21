"""A rough count of the data the database sends us, against Neon's 5 GB a month.

Neon's free plan allows 5 GB of network transfer a month; running out took the
site down in October 2026. Neon's exact figure needs an API key, and the owner
chose this rough in-app estimate instead (2026-12-21, CONSOLE_UPDATE_PLAN Step 6).

**How it counts.** After every query, the size of the result is estimated from
the result psycopg already holds in memory - no extra query, nothing read
twice. Up to ``SAMPLE_ROWS`` rows are measured value by value and the rest
assumed to be the same size, then the wire protocol's framing is added. Every
``FLUSH_EVERY`` the process writes one row to ``db_transfer_samples``, and only
right after a query of its own, so the meter never wakes a suspended database.
Whatever is still unwritten when the process exits is written then.

**What it cannot see, so the real figure is higher:** anything that does not go
through ``app.db`` - psql, the Neon console's SQL editor, ``pg_dump`` backups,
the content factory's own connection - and TLS overhead. A later row in a
result that is far bigger than the first ``SAMPLE_ROWS`` is undercounted.

**It must never break a query.** Every failure inside the hook is swallowed;
a failed write keeps the count for the next try and logs a warning.
"""

from __future__ import annotations

import atexit
import calendar
import contextlib
import datetime as dt
import logging
import os
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Protocol

from sqlalchemy import Engine, event, func, insert, select
from sqlalchemy.orm import Session

from app.models.db_transfer import DbTransferSample

log = logging.getLogger(__name__)

#: Neon free plan: 5 GB of network transfer a month. Decimal GB, so the warning
#: comes a little early rather than a little late.
CAP_BYTES = 5_000_000_000
WARN_SHARE = 0.70
#: Rows measured value by value; the rest are assumed the same size.
SAMPLE_ROWS = 64
#: Wire-protocol framing (PostgreSQL v3): per query the RowDescription,
#: CommandComplete and ReadyForQuery messages; per row a DataRow header
#: (type 1 + length 4 + field count 2); per value a 4-byte length.
PER_QUERY = 64
PER_COLUMN = 32  # one RowDescription entry: name + 18 bytes of metadata
PER_ROW = 7
PER_VALUE = 4
#: Opening a connection: the TLS handshake (Neon's certificate chain is most
#: of it) plus authentication and the startup parameters. Neon drops idle
#: connections, so a quiet site reconnects often and this adds up.
PER_CONNECT = 6_000
FLUSH_EVERY = dt.timedelta(minutes=10)
#: A projection from less than this much counting is noise.
PROJECT_AFTER = dt.timedelta(days=1)


# --- the estimate (pure) --------------------------------------------------------


class Result(Protocol):
    """The part of ``psycopg.pq.PGresult`` the estimate reads."""

    @property
    def ntuples(self) -> int: ...

    @property
    def nfields(self) -> int: ...

    def get_value(self, row_number: int, column_number: int) -> bytes | None: ...


def estimate_result_bytes(result: Result | None) -> tuple[int, int]:
    """(rows, estimated bytes on the wire) for one query's result."""
    if result is None:
        return 0, PER_QUERY
    rows, cols = result.ntuples, result.nfields
    if cols == 0:
        return 0, PER_QUERY
    framing = PER_QUERY + cols * PER_COLUMN + rows * (PER_ROW + cols * PER_VALUE)
    if rows == 0:
        return 0, framing
    sampled = min(rows, SAMPLE_ROWS)
    data = 0
    for r in range(sampled):
        for c in range(cols):
            value = result.get_value(r, c)
            if value is not None:
                data += len(value)
    return rows, framing + data * rows // sampled


# --- counting in a process ------------------------------------------------------


@dataclass(frozen=True)
class Sample:
    window_start: dt.datetime
    window_end: dt.datetime
    queries: int
    rows: int
    bytes_est: int


@dataclass
class _Pending:
    start: dt.datetime | None = None
    end: dt.datetime | None = None
    queries: int = 0
    rows: int = 0
    bytes_est: int = 0


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


_local = threading.local()


@contextmanager
def _quiet() -> Iterator[None]:
    """The meter's own write is not counted (and cannot recurse)."""
    _local.quiet = True
    try:
        yield
    finally:
        _local.quiet = False


class TransferMeter:
    """Adds up one process's results; hands them to ``write`` in batches."""

    def __init__(
        self,
        write: Callable[[Sample], None],
        *,
        clock: Callable[[], dt.datetime] = _utcnow,
        flush_every: dt.timedelta = FLUSH_EVERY,
    ) -> None:
        self._write = write
        self._clock = clock
        self._flush_every = flush_every
        self._lock = threading.Lock()
        self._pending = _Pending()
        self._last_flush = clock()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    def record(self, rows: int, nbytes: int, *, query: bool = True) -> bool:
        """Count one query (or, with ``query=False``, a new connection).
        True when a flush is due."""
        now = self._clock()
        with self._lock:
            p = self._pending
            p.start = p.start or now
            p.end = now
            p.queries += int(query)
            p.rows += rows
            p.bytes_est += nbytes
            return now - self._last_flush >= self._flush_every

    def take(self) -> Sample | None:
        with self._lock:
            p = self._pending
            # Pending means anything recorded - a reconnect alone still counts.
            if p.start is None or p.end is None:
                return None
            self._pending = _Pending()
            self._last_flush = self._clock()
            return Sample(p.start, p.end, p.queries, p.rows, p.bytes_est)

    def put_back(self, s: Sample) -> None:
        with self._lock:
            p = self._pending
            p.start = min(s.window_start, p.start) if p.start else s.window_start
            p.end = max(s.window_end, p.end) if p.end else s.window_end
            p.queries += s.queries
            p.rows += s.rows
            p.bytes_est += s.bytes_est

    def flush(self) -> bool:
        """Write what is pending. False (and the count kept) if the write failed."""
        sample = self.take()
        if sample is None:
            return True
        try:
            with _quiet():
                self._write(sample)
        except Exception as exc:  # noqa: BLE001 - a meter must not take anything down
            log.warning("db transfer meter: could not write a sample (%s); kept for later", exc)
            self.put_back(sample)
            return False
        return True

    def kick(self) -> None:
        """Flush on the background thread, started on first use."""
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="db-transfer", daemon=True)
            self._thread.start()
        self._wake.set()

    def _run(self) -> None:
        while True:
            self._wake.wait()
            self._wake.clear()
            self.flush()


def process_label(argv: Sequence[str]) -> str:
    """``uvicorn``, ``workers.data_refresh``, ``scripts.ingest_vahan``..."""
    if not argv or not argv[0]:
        return "python"
    # Either separator, whatever system reads it: a Windows path on Linux is one name.
    path = PurePosixPath(argv[0].replace("\\", "/"))
    if path.parent.name in ("scripts", "workers"):
        return f"{path.parent.name}.{path.stem}"[:64]
    return (path.stem or "python")[:64]


def host_kind(environ: Mapping[str, str]) -> str:
    # Hugging Face sets SPACE_ID inside every Space.
    return "space" if environ.get("SPACE_ID") else "elsewhere"


def write_sample(engine: Engine, kind: str, process: str, s: Sample) -> None:
    """One row in db_transfer_samples, in its own short transaction."""
    with engine.begin() as conn:
        conn.execute(
            insert(DbTransferSample).values(
                window_start=s.window_start,
                window_end=s.window_end,
                host_kind=kind,
                process=process,
                queries=s.queries,
                rows=s.rows,
                bytes_est=s.bytes_est,
            )
        )


def install(
    engine: Engine,
    *,
    argv: Sequence[str],
    environ: Mapping[str, str] = os.environ,
) -> TransferMeter | None:
    """Count every result ``engine`` receives. Postgres only; off under pytest
    and when ``DB_TRANSFER_METER`` is ``off``."""
    if engine.dialect.name != "postgresql":
        return None
    if environ.get("DB_TRANSFER_METER", "on").strip().lower() in ("off", "0", "false"):
        return None
    process = process_label(argv)
    if process.startswith("pytest"):
        return None
    kind = host_kind(environ)

    def write(s: Sample) -> None:
        write_sample(engine, kind, process, s)

    meter = TransferMeter(write)

    @event.listens_for(engine, "after_cursor_execute")
    def _after(
        conn: Any, cursor: Any, statement: Any, parameters: Any, context: Any, executemany: Any
    ) -> None:
        if getattr(_local, "quiet", False):
            return
        try:
            rows, nbytes = estimate_result_bytes(getattr(cursor, "pgresult", None))
            if meter.record(rows, nbytes):
                meter.kick()
        except Exception:  # noqa: BLE001, S110 - never break a query for a meter
            pass

    @event.listens_for(engine, "connect")
    def _connect(dbapi_connection: Any, connection_record: Any) -> None:
        if getattr(_local, "quiet", False):
            return
        with contextlib.suppress(Exception):  # never break a connect for a meter
            meter.record(0, PER_CONNECT, query=False)

    atexit.register(meter.flush)
    return meter


# --- the month, for the console -------------------------------------------------


@dataclass(frozen=True)
class SourceUse:
    host_kind: str
    process: str
    bytes_est: int
    queries: int


@dataclass(frozen=True)
class TransferMonth:
    month_start: dt.datetime
    #: When counting began this month: the 1st, or the meter's first row if later.
    counted_since: dt.datetime | None
    bytes_est: int
    queries: int
    cap_bytes: int
    share: float
    #: The whole month at the rate counted so far; None until a day is counted.
    projected_bytes: int | None
    projected_share: float | None
    #: no data | ok | warn
    state: str
    by_source: list[SourceUse] = field(default_factory=list)


def month_start(now: dt.datetime) -> dt.datetime:
    return dt.datetime(now.year, now.month, 1, tzinfo=dt.UTC)


def fold_month(
    sources: Sequence[SourceUse], now: dt.datetime, first_ever: dt.datetime | None
) -> TransferMonth:
    start = month_start(now)
    used = sum(s.bytes_est for s in sources)
    since = max(start, first_ever) if first_ever else None
    projected: int | None = None
    if since is not None and now - since >= PROJECT_AFTER:
        days = calendar.monthrange(now.year, now.month)[1]
        rate = used / (now - since).total_seconds()
        projected = round(rate * days * 86_400)
    share = used / CAP_BYTES
    p_share = projected / CAP_BYTES if projected is not None else None
    if since is None:
        state = "no data"
    elif share >= WARN_SHARE or (p_share is not None and p_share >= WARN_SHARE):
        state = "warn"
    else:
        state = "ok"
    return TransferMonth(
        month_start=start,
        counted_since=since,
        bytes_est=used,
        queries=sum(s.queries for s in sources),
        cap_bytes=CAP_BYTES,
        share=share,
        projected_bytes=projected,
        projected_share=p_share,
        state=state,
        by_source=sorted(sources, key=lambda s: -s.bytes_est),
    )


def load_month(session: Session, now: dt.datetime) -> TransferMonth:
    """Two small aggregates over this month's rows."""
    T = DbTransferSample  # noqa: N806
    rows = session.execute(
        select(T.host_kind, T.process, func.sum(T.bytes_est), func.sum(T.queries))
        .where(T.window_end >= month_start(now))
        .group_by(T.host_kind, T.process)
    ).all()
    first = session.execute(select(func.min(T.window_start))).scalar()
    if first is not None and first.tzinfo is None:  # SQLite in tests
        first = first.replace(tzinfo=dt.UTC)
    sources = [SourceUse(str(k), str(p), int(b or 0), int(q or 0)) for k, p, b, q in rows]
    return fold_month(sources, now, first)
