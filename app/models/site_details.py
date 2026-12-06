"""What a customer told us about their own site - the details link.

The owner sends a customer a private link (``/details/<token>``); the customer
answers what only someone standing on the plot knows: gate width, parking,
plot size, rent, lighting, phone signal, a second way in. Owner's call,
2026-12-06: these come from the customer, by link, after they are a lead -
not as extra screens in the public assessment.

Append-only, like ``sites``: a customer who corrects an answer writes a NEW
row, and the report reads the latest one. The old answer stays, so "the
report said 6 m because you told us 6 m on the 4th" is always answerable.

Every column is nullable because "I don't know" is an answer, not a gap the
form refuses. Money in paise, as everywhere.
"""

from __future__ import annotations

import datetime as dt
import uuid

from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Identity, Integer, Uuid
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.models.api_usage import BigIntPk
from app.models.base import Base


class SiteDetails(Base):
    __tablename__ = "site_details"

    id: Mapped[int] = mapped_column(BigIntPk, Identity(), primary_key=True)
    site_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(), ForeignKey("sites.site_id"), nullable=False, index=True
    )
    submitted_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    entry_exit_width_m: Mapped[float | None] = mapped_column(Float)
    #: Cars that can park or wait on the plot, charging bays not counted.
    parking_spaces: Mapped[int | None] = mapped_column(Integer)
    plot_area_m2: Mapped[float | None] = mapped_column(Float)
    #: True means the customer owns the land and pays no rent.
    owns_land: Mapped[bool | None] = mapped_column(Boolean)
    rent_paise_per_month: Mapped[int | None] = mapped_column(BigInteger)
    night_lit: Mapped[bool | None] = mapped_column(Boolean)
    signal_good: Mapped[bool | None] = mapped_column(Boolean)
    second_entrance: Mapped[bool | None] = mapped_column(Boolean)
