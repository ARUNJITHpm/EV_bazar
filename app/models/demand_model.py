"""``demand_models`` - the fitted numbers behind a demand model.

Append-only. Kept in the database and not in the repository because the
repository is public and the numbers come from private usage records. No API
route serves this table.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import JSON, DateTime, Identity, Integer, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class DemandModel(Base):
    __tablename__ = "demand_models"

    id: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    model_version: Mapped[str] = mapped_column(String(32), nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    #: Hash of the usage file the numbers were read from.
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    fitted_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
