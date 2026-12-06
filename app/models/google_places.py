"""Every Google Maps answer the report pays for, kept for good.

Owner's call, 2026-12-06: a Google lookup for a location is paid for once,
ever. Each answer (the town a site sits in, the EV stations within 10 km) is
stored here under a key made from the lookup kind and the site's coordinates
to five decimals (about 1 m), and read back before any call is made.

**Rows never expire and are never deleted.** Do not add a TTL or a clean-up
job. A stored answer carries ``fetched_at``, and the report prints that date
next to the value, so an old answer is visible as old rather than refreshed
behind anyone's back. To refresh one deliberately, a new kind/key is the
honest route, not an UPDATE.

Misses are stored too (``raw_response`` holds Google's empty answer): a spot
Google has nothing for is not asked again.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import JSON, DateTime, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

JsonColumn = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")


class GooglePlaceCache(Base):
    __tablename__ = "google_place_cache"

    #: ``<kind>:<lat 5dp>,<lng 5dp>``, e.g. ``locality:8.56700,76.87300``.
    cache_key: Mapped[str] = mapped_column(String(160), primary_key=True)
    #: locality | ev_stations_10km
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    fetched_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    #: Google's full JSON answer, so a later question can be answered from it
    #: without paying again.
    raw_response: Mapped[dict[str, Any] | None] = mapped_column(JsonColumn)
