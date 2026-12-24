"""Saving and reading what a customer answered in the public assessment."""

from __future__ import annotations

import uuid
from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.report.teaser import Taps
from app.models.site_answers import SiteAnswers

ANSWERS: tuple[str, ...] = ("space", "transformer_kva", "transformer_distance_m", "intent")


def save_answers(session: Session, site_id: uuid.UUID, taps: Taps) -> SiteAnswers | None:
    """Append one row, or nothing when no question was answered - which is what
    the first call for every pin looks like."""
    given = {name: getattr(taps, name) for name in ANSWERS}
    if all(value is None for value in given.values()):
        return None
    row = SiteAnswers(site_id=site_id, **given)
    session.add(row)
    session.flush()
    return row


def latest_answers(
    session: Session, site_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, SiteAnswers]:
    """The newest answers per site, in one read."""
    rows = session.scalars(
        select(SiteAnswers).where(SiteAnswers.site_id.in_(site_ids)).order_by(SiteAnswers.id)
    )
    return {row.site_id: row for row in rows}
