"""What a customer answered in the public assessment.

The pin is saved to ``sites`` before any question is asked, so the answers need
a row of their own; without it they were priced once and forgotten. Append-only,
like ``site_details``: changing an answer and running again writes a new row and
the latest one is read. NULL means the question was skipped.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import DateTime, Float, ForeignKey, Identity, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.models.api_usage import BigIntPk
from app.models.base import Base


class SiteAnswers(Base):
    __tablename__ = "site_answers"

    id: Mapped[int] = mapped_column(BigIntPk, Identity(), primary_key=True)
    site_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("sites.site_id"), nullable=False, index=True
    )
    answered_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    #: small | medium | large
    space: Mapped[str | None] = mapped_column(String(16))
    transformer_kva: Mapped[float | None] = mapped_column(Float)
    transformer_distance_m: Mapped[float | None] = mapped_column(Float)
    intent: Mapped[str | None] = mapped_column(String(32))
