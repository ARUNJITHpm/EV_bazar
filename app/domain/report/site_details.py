"""Customer-stated site details: the link, the answers, and what the report does with them.

Owner's call, 2026-12-06: the facts only someone standing on the plot knows
(gate width, parking, plot size, rent, lighting, phone signal, a second way
in) are asked of the customer through a private link the owner sends after
the customer is a lead. Nothing is added to the public assessment.

Three parts, kept apart:

* ``details_token`` / ``site_for_token`` - the link. The token is the site id
  plus an HMAC of it, so a link cannot be guessed from another and no table
  of tokens has to be kept. Pure functions; the caller supplies the secret.
* ``save_details`` / ``latest_details`` - the append-only table.
* ``CustomerDetails`` - the plain value the report assembler reads. The
  assembler never touches the database for it; the spec carries it in.

A customer's answer is a SOURCE, not a measurement. The report prints each
one with "customer-stated" and the date it was given, so a reader can tell a
survey reading from a sentence typed on a phone.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.site_details import SiteDetails

#: Domain separation: a token minted here can never be replayed as some other
#: signed value that happens to use the same secret.
_PURPOSE = b"chargeworthy.site-details.v1:"
_SIG_BYTES = 12


def _sig(secret: str, site_id: uuid.UUID) -> str:
    mac = hmac.new(secret.encode(), _PURPOSE + site_id.bytes, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac[:_SIG_BYTES]).decode().rstrip("=")


def details_token(secret: str, site_id: uuid.UUID) -> str:
    """The path segment of a site's details link."""
    return f"{site_id.hex}.{_sig(secret, site_id)}"


def site_for_token(secret: str, token: str) -> uuid.UUID | None:
    """The site a token was minted for, or None for anything forged or mangled."""
    head, sep, sig = token.partition(".")
    if not sep or len(head) != 32:
        return None
    try:
        site_id = uuid.UUID(hex=head)
    except ValueError:
        return None
    return site_id if hmac.compare_digest(sig, _sig(secret, site_id)) else None


@dataclass(frozen=True)
class CustomerDetails:
    """The latest answers for one site. ``None`` on a field means "don't know"."""

    submitted_on: dt.date
    entry_exit_width_m: float | None = None
    parking_spaces: int | None = None
    plot_area_m2: float | None = None
    owns_land: bool | None = None
    rent_paise_per_month: int | None = None
    night_lit: bool | None = None
    signal_good: bool | None = None
    second_entrance: bool | None = None

    @property
    def stated_rent_paise(self) -> int | None:
        """Monthly rent the customer gave, 0 if they own the land, None if unknown."""
        if self.owns_land:
            return 0
        return self.rent_paise_per_month

    @property
    def source(self) -> str:
        return f"customer-stated · {self.submitted_on.isoformat()}"


ANSWER_FIELDS: tuple[str, ...] = (
    "entry_exit_width_m",
    "parking_spaces",
    "plot_area_m2",
    "owns_land",
    "rent_paise_per_month",
    "night_lit",
    "signal_good",
    "second_entrance",
)


def _to_details(row: SiteDetails) -> CustomerDetails:
    return CustomerDetails(
        submitted_on=row.submitted_at.date(),
        **{name: getattr(row, name) for name in ANSWER_FIELDS},
    )


def save_details(session: Session, site_id: uuid.UUID, answers: dict[str, object]) -> SiteDetails:
    """Append one submission. A correction is a new row, never an UPDATE."""
    clean = {name: answers.get(name) for name in ANSWER_FIELDS}
    if clean["owns_land"]:
        # Owning the land and paying rent on it cannot both be true; the
        # ownership answer wins and the rent is not stored.
        clean["rent_paise_per_month"] = None
    row = SiteDetails(site_id=site_id, **clean)
    session.add(row)
    session.flush()
    return row


def latest_details(session: Session, site_id: uuid.UUID) -> CustomerDetails | None:
    row = session.scalars(
        select(SiteDetails)
        .where(SiteDetails.site_id == site_id)
        .order_by(SiteDetails.submitted_at.desc(), SiteDetails.id.desc())
        .limit(1)
    ).first()
    return None if row is None else _to_details(row)
