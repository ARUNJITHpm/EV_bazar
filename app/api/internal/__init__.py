"""Internal API - consumed by our own SPA only.

Not a contract with anyone outside the building, so it may be reshaped
whenever the UI needs a different shape. That freedom is exactly why it is
kept apart from ``api/v1`` (AGENTS.md).

Two groups, and the split is the access-control boundary (PLAN C.0):

    open      liveness and readiness probes, plus login itself. No business
              data: a status code and whether the database answers.
    guarded   everything else, behind ``require_operator`` at the ROUTER
              level - so a new panel is protected because it was added here,
              not because its author remembered a decorator.

If you are adding a console endpoint, add it to ``guarded``. Adding it to the
open group should feel like a decision, because it is one.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.internal import (
    assess,
    competitors,
    console_auth,
    db_transfer,
    details,
    document,
    explore,
    forecast,
    geocoding,
    health,
    jobs,
    lookup,
    network,
    operators,
    outputs,
    owner,
    owner_console,
    poller,
    progress,
    reports,
    vahan,
    vahan_phone,
)
from app.api.internal.console_auth import require_operator
from app.api.internal.ratelimit import rate_limit, report_read_limit

router = APIRouter()

# --- open ------------------------------------------------------------------
router.include_router(health.router, tags=["internal-health"])
router.include_router(
    poller.public_router,
    tags=["internal-poller"],
    dependencies=[Depends(poller.require_scraper)],
)
router.include_router(console_auth.router, tags=["console-auth"])
# Reports are open BY DECISION: the report page is customer-facing and the
# customer holds a link, not a login. The report id is the capability - see
# the module docstring.
router.include_router(
    reports.router,
    tags=["internal-reports"],
    dependencies=[Depends(report_read_limit)],
)
# /assess is open for the same reason: it is the funnel's front door, and the
# customer dropping the pin holds no login. It writes exactly one thing - a
# `sites` lead row - and prices from typed tariffs; nothing paid, nothing keyed.
# It is throttled precisely BECAUSE it is the one open write: a per-IP ceiling
# on how fast a single caller can log leads (api/internal/ratelimit.py).
router.include_router(
    assess.router,
    tags=["internal-assess"],
    dependencies=[Depends(rate_limit)],
)

# The owner upload's station picker: public inventory only, read-only, and
# throttled for the same reason /assess is.
router.include_router(
    details.router,
    tags=["internal-details"],
    dependencies=[Depends(rate_limit)],
)

router.include_router(
    owner.router,
    tags=["internal-owner"],
    dependencies=[Depends(rate_limit)],
)

# The VAHAN phone runner's progress reports: the phone holds no console login,
# so this one write is keyed by its own upload-only token instead (404 when no
# token is configured) and throttled like the other open writes. It appends a
# progress row and nothing else.
router.include_router(
    vahan_phone.ingest_router,
    tags=["internal-vahan"],
    dependencies=[Depends(rate_limit)],
)

# --- guarded ---------------------------------------------------------------
guarded = APIRouter(dependencies=[Depends(require_operator)])
guarded.include_router(
    poller.router,
    tags=["internal-poller"],
    dependencies=[Depends(poller.require_scraper)],
)
guarded.include_router(geocoding.router, tags=["internal-geocoding"])
guarded.include_router(lookup.router, tags=["internal-lookup"])
guarded.include_router(explore.router, tags=["internal-explore"])
guarded.include_router(forecast.router, tags=["internal-forecast"])
guarded.include_router(outputs.router, tags=["internal-outputs"])
guarded.include_router(progress.router, tags=["internal-progress"])
guarded.include_router(competitors.router, tags=["internal-competitors"])
guarded.include_router(document.router, tags=["internal-document"])
guarded.include_router(network.router, tags=["internal-network"])
guarded.include_router(operators.router, tags=["internal-operators"])
guarded.include_router(vahan.router, tags=["internal-vahan"])
guarded.include_router(vahan_phone.router, tags=["internal-vahan"])
guarded.include_router(details.console_router, tags=["internal-details"])
guarded.include_router(jobs.router, tags=["internal-jobs"])
guarded.include_router(db_transfer.router, tags=["internal-db-transfer"])
guarded.include_router(owner_console.router, tags=["internal-owners"])

router.include_router(guarded)
