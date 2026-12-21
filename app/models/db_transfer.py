"""Append-only estimates of how much data the database sent this app.

Neon's free plan allows 5 GB of network transfer a month, and running out took
the site down in October 2026. Neon's own figure needs an API key; the owner
chose a rough in-app estimate instead (2026-12-21). Each process that talks to
the database through ``app.db`` adds up the size of every result it receives
and writes one row here every ten minutes or so (``app/metering/db_transfer.py``).
Rows are never updated or deleted; the month's figure is their sum.
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Identity, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class DbTransferSample(Base):
    __tablename__ = "db_transfer_samples"

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer(), "sqlite"), Identity(), primary_key=True
    )
    #: The span of queries this row covers.
    window_start: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    window_end: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    #: ``space`` (the Hugging Face Space) or ``elsewhere`` (the laptop, a script).
    host_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    #: Which program: ``uvicorn``, ``workers.data_refresh``, ``scripts.ingest_vahan``...
    process: Mapped[str] = mapped_column(String(64), nullable=False)
    queries: Mapped[int] = mapped_column(Integer, nullable=False)
    rows: Mapped[int] = mapped_column(BigInteger, nullable=False)
    #: Estimated bytes the database sent for those queries (results + protocol).
    bytes_est: Mapped[int] = mapped_column(BigInteger, nullable=False)

    __table_args__ = (
        Index("ix_db_transfer_window_end", "window_end"),
        CheckConstraint(
            "queries >= 0 AND rows >= 0 AND bytes_est >= 0", name="ck_db_transfer_nonneg"
        ),
        CheckConstraint("host_kind IN ('space','elsewhere')", name="ck_db_transfer_host"),
    )
