"""Reading and writing the private fitted numbers (``demand_models``)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.demand.usage import MODEL_VERSION, UsageModel, model_from_params
from app.models.demand_model import DemandModel


def latest_usage_model(session: Session, version: str = MODEL_VERSION) -> UsageModel | None:
    """The newest fit of this version, or None before the first one is stored."""
    params = session.execute(
        select(DemandModel.params)
        .where(DemandModel.model_version == version)
        .order_by(DemandModel.id.desc())
        .limit(1)
    ).scalar_one_or_none()
    return None if params is None else model_from_params(params)


def save_usage_model(session: Session, params: dict[str, Any], *, source_sha256: str) -> None:
    """Append one fit. A refit is a new row; old rows are never changed."""
    model_from_params(params)
    session.add(
        DemandModel(
            model_version=str(params["model_version"]), params=params, source_sha256=source_sha256
        )
    )
    session.flush()
