"""Normalized contracts. Unknown facts are never filled from headline sentiment."""
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class EvaluationMode(str, Enum):
    LIVE = "LIVE"
    HISTORICAL_REPLAY = "HISTORICAL_REPLAY"


class DataOrigin(str, Enum):
    UNKNOWN = "UNKNOWN"
    DEVELOPMENT_SYNTHETIC = "DEVELOPMENT_SYNTHETIC"
    FIXTURE = "FIXTURE"
    PRODUCTION = "PRODUCTION"


class TimeBoundary(str, Enum):
    PUBLIC_INFORMATION_TIME = "PUBLIC_INFORMATION_TIME"
    SYSTEM_OBSERVATION_TIME = "SYSTEM_OBSERVATION_TIME"


class Verification(str, Enum):
    VERIFIED = "VERIFIED"
    UNVERIFIED = "UNVERIFIED"
    DISPUTED = "DISPUTED"


class Lifecycle(str, Enum):
    ACTIVE = "ACTIVE"
    CORRECTED = "CORRECTED"
    SUPERSEDED = "SUPERSEDED"
    RETRACTED = "RETRACTED"


class Relationship(str, Enum):
    NONE = "NONE"
    CONFIRMS = "CONFIRMS"
    DENIES = "DENIES"
    CORRECTS = "CORRECTS"
    SUPERSEDES = "SUPERSEDES"


class Overlap(str, Enum):
    CONFIRMED_OVERLAP = "CONFIRMED_OVERLAP"
    POSSIBLE_OVERLAP = "POSSIBLE_OVERLAP"
    DISTINCT_SUPPORTED = "DISTINCT_SUPPORTED"
    CHECK_UNAVAILABLE = "CHECK_UNAVAILABLE"


CATEGORIES = (
    "RESULTS", "ORDER_CONTRACT", "CAPACITY_CAPEX", "GUIDANCE_OUTLOOK",
    "PRODUCT_LAUNCH", "REGULATORY", "LEGAL", "MANAGEMENT_GOVERNANCE",
    "MA_INVESTMENT_DIVESTMENT", "FINANCING_DEBT", "RATING_CREDIT",
    "CUSTOMER_SUPPLIER", "OPERATIONAL_DISRUPTION", "SECTOR", "MACRO",
    "COMMODITY_FX_RATE", "OTHER", "UNKNOWN",
)
HORIZONS = ("SHORT_TERM", "MEDIUM_TERM", "LONG_TERM")


@dataclass(frozen=True)
class SecurityIdentity:
    exchange: str
    security_id: str
    symbol: str
    company_id: str
    provenance: str
    aliases: tuple[str, ...] = ()
    ambiguous_aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class AffectedEntity:
    company_id: str | None = None
    exchange: str | None = None
    security_id: str | None = None
    symbol: str | None = None
    alias: str | None = None
    role: str = "UNKNOWN"
    provenance: str | None = None
    related_company_id: str | None = None
    relationship_basis: str | None = None
    relevance_basis: str | None = None


@dataclass(frozen=True)
class NewsClaim:
    claim_id: str
    economic_event_id: str | None = None
    identity_basis: str | None = None
    independence_basis: str | None = None
    category: str = "UNKNOWN"
    effect: str = "UNKNOWN"
    fact_basis: str | None = None
    materiality: str = "UNKNOWN"
    materiality_basis: str | None = None
    verification: str = "UNVERIFIED"
    verification_basis: str | None = None
    verification_source_class: str = "UNKNOWN"
    lifecycle: str = "ACTIVE"
    relationship: str = "NONE"
    target_event_id: str | None = None
    distinct_basis: str | None = None
    official_reference: str | None = None
    horizons: tuple[str, ...] = ()
    entities: tuple[AffectedEntity, ...] = ()
    structured: bool = False


@dataclass(frozen=True)
class NewsItem:
    item_id: str
    provider_id: str
    publisher: str
    title: str
    published_at: datetime | None
    first_observed_at: datetime | None = None
    updated_at: datetime | None = None
    revision_at: datetime | None = None
    timestamp_basis: str = "UNKNOWN"
    timestamp_trusted: bool = False
    historical_version_available: bool = False
    content_hash: str | None = None
    url: str | None = None
    provider_reference: str | None = None
    summary: str | None = None
    source_class: str = "UNKNOWN"
    story_id: str | None = None
    provenance: str | None = None
    claims: tuple[NewsClaim, ...] = ()
    # Only explicitly safe scalar metadata is retained by normalization.
    raw_metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RetrievalAudit:
    query: str
    filter: str = "SECURITY_ONLY"
    pages_requested: int = 0
    pages_completed: int = 0
    pagination_complete: bool = False
    provider_coverage: str = "UNKNOWN"
    truncated: bool = False
    partial_failure: bool = False
    sentiment_filtered: bool = False


@dataclass(frozen=True)
class NewsBatch:
    provider_id: str
    items: tuple[Any, ...] = ()
    state: str = "CHECKED_EMPTY"
    retrieval: RetrievalAudit = field(default_factory=lambda: RetrievalAudit(""))
    error_type: str | None = None
    origin: DataOrigin = DataOrigin.UNKNOWN


@dataclass(frozen=True)
class CatalystFact:
    economic_event_id: str
    company_id: str
    published_at: datetime
    first_observed_at: datetime | None = None
    official_reference: str | None = None
    historical_version_available: bool = False


@dataclass(frozen=True)
class CatalystCoverage:
    facts: tuple[CatalystFact, ...] = ()
    complete: bool = False
    checked_at: datetime | None = None
    historical_version_available: bool = False


@dataclass(frozen=True)
class NewsResult:
    state: str
    horizons: dict[str, dict]
    metadata: dict
    origins: tuple[DataOrigin, ...] = ()

    def as_decision_evidence(self):
        available = any(h["available"] for h in self.horizons.values())
        origins = [origin.value for origin in self.origins]
        production_suitable = bool(self.origins) and all(origin == DataOrigin.PRODUCTION for origin in self.origins)
        # No scalar fallback can broadcast one horizon into the other two.
        return {"available": available, "score": None, "confidence": 0.0,
                "state": self.state, "horizons": self.horizons,
                "metadata": {**self.metadata, "data_origins": origins,
                             "production_suitable": production_suitable}, "reasons": (self.state,),
                "data_origins": origins, "production_suitable": production_suitable}
