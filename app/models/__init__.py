"""SQLAlchemy models - one module per table group (STACK.md section 2).

Import every model module here so ``Base.metadata`` is fully populated by
the time Alembic autogenerate runs. A model that is not imported here is a
migration that silently does not get written.
"""

from __future__ import annotations

from app.models.api_usage import BILLABLE_STATUSES, ApiUsageEvent, UsageStatus
from app.models.base import Base
from app.models.cea import CeaEvConsumption
from app.models.charger_status import (
    ChargerStatusEvent,
    ConnectorState,
    ConnectorStatus,
    PollOutcome,
    PollRawPayload,
    PollRun,
    Transition,
)
from app.models.charging import (
    Charger,
    ChargerListing,
    Connector,
    Cpo,
    CpoAlias,
    DataSource,
    ScrapedRecord,
    Station,
    StationListing,
)
from app.models.competitors import CompetitorStation
from app.models.data_refresh import DataRefreshEvent
from app.models.db_transfer import DbTransferSample
from app.models.demand_model import DemandModel
from app.models.geocode import GeocodeCache
from app.models.google_places import GooglePlaceCache
from app.models.manual_queue import GeocodeManualQueue, QueueStatus
from app.models.owner import (
    OwnerAccount,
    OwnerBill,
    OwnerBillImage,
    OwnerConnectorRecord,
    OwnerForecastRecord,
    OwnerReading,
    OwnerStationRecord,
    OwnerSubmission,
)
from app.models.owner_grid import OwnerGridConsent, OwnerGridRevision, OwnerOutageRevision
from app.models.predictions import Prediction
from app.models.price_cards import ProviderPriceCard
from app.models.reference import (
    District,
    DistrictNameCrosswalk,
    Pincode,
    ReferenceLayer,
    State,
)
from app.models.report import Report
from app.models.roaming import (
    RoamingAgreement,
    RoamingSighting,
    RoamingSweep,
    RoamingTarget,
)
from app.models.schema_version import SchemaVersion
from app.models.site import Site
from app.models.site_answers import SiteAnswers
from app.models.site_details import SiteDetails
from app.models.tariffs import ElectricityTariff, SubsidyRule
from app.models.vahan import VahanEvRegistration, VahanMonthlyRegistration, VahanPhoneStatus

__all__ = [
    "BILLABLE_STATUSES",
    "ApiUsageEvent",
    "Base",
    "CeaEvConsumption",
    "Charger",
    "ChargerListing",
    "ChargerStatusEvent",
    "CompetitorStation",
    "Connector",
    "ConnectorState",
    "ConnectorStatus",
    "Cpo",
    "CpoAlias",
    "DataSource",
    "DemandModel",
    "DataRefreshEvent",
    "DbTransferSample",
    "District",
    "DistrictNameCrosswalk",
    "ElectricityTariff",
    "GeocodeCache",
    "GeocodeManualQueue",
    "GooglePlaceCache",
    "Pincode",
    "PollOutcome",
    "PollRawPayload",
    "OwnerGridConsent",
    "OwnerGridRevision",
    "OwnerOutageRevision",
    "OwnerAccount",
    "OwnerBill",
    "OwnerBillImage",
    "OwnerConnectorRecord",
    "OwnerForecastRecord",
    "OwnerReading",
    "OwnerStationRecord",
    "OwnerSubmission",
    "PollRun",
    "Prediction",
    "ProviderPriceCard",
    "QueueStatus",
    "ReferenceLayer",
    "Report",
    "RoamingAgreement",
    "RoamingSighting",
    "RoamingSweep",
    "RoamingTarget",
    "SchemaVersion",
    "ScrapedRecord",
    "Site",
    "SiteAnswers",
    "SiteDetails",
    "State",
    "Station",
    "StationListing",
    "SubsidyRule",
    "Transition",
    "UsageStatus",
    "VahanEvRegistration",
    "VahanMonthlyRegistration",
    "VahanPhoneStatus",
]
