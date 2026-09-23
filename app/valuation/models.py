from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from typing import Mapping, Protocol

from app.fundamentals.models import CompanyFinancialType, FundamentalHistory


class ValuationState(str, Enum):
    REASONABLE = "REASONABLE"
    PREMIUM_JUSTIFIED = "PREMIUM_JUSTIFIED"
    STRETCHED = "STRETCHED"
    EXTREME_EXPECTATIONS = "EXTREME_EXPECTATIONS"
    VALUE_TRAP_RISK = "VALUE_TRAP_RISK"
    MIXED_CONTEXT = "MIXED_CONTEXT"
    UNAVAILABLE = "UNAVAILABLE"


class ValuationComparisonProvider(Protocol):
    """Future context-only boundary; deliberately no current implementation.

    Implementations must return provenance, available_at and valid peer count,
    enforce min_peers and UNKNOWN-sector exclusion, and use historical
    denominator snapshots for own-range observations. No implied score owner.
    """
    def peer_context(self, symbol: str, sector_id: str, *, evaluation_time: datetime,
                     min_peers: int) -> Mapping: ...

    def historical_context(self, symbol: str, *, evaluation_time: datetime) -> Mapping: ...


@dataclass(frozen=True)
class ShareBasisReconciliation:
    """Provider attestation for the exact attached price and EPS basis ID.

    Covers share changes/corporate actions through reconciled_through. A price
    adjustment flag or EPS verification alone is not this attestation.
    """
    basis_id: str
    available_at: datetime
    reconciled_through: datetime
    source: str


@dataclass(frozen=True)
class PriceReference:
    value: float
    as_of: datetime
    available_at: datetime
    source: str
    currency: str = "INR"
    share_basis_reconciliation: ShareBasisReconciliation | None = None


@dataclass(frozen=True)
class ValuationInputs:
    symbol: str
    evaluation_time: datetime
    price: PriceReference | None = None
    history: FundamentalHistory | None = None
    mode: str = "LIVE"
    sector_id: str = "UNKNOWN"


@dataclass(frozen=True)
class ValuationMetric:
    status: str = "UNAVAILABLE"
    value: float | None = None
    unit: str = "MULTIPLE"
    reason: str | None = None
    basis: str | None = None
    denominator: float | None = None
    periods: tuple[str, ...] = ()
    available_at: datetime | None = None
    sources: tuple[str, ...] = ()
    period_start: date | None = None
    period_end: date | None = None
    eps_kind: str | None = None
    eps_scope: str | None = None


@dataclass(frozen=True)
class ValuationAnalysis:
    symbol: str
    evaluation_time: datetime | None
    state: ValuationState = ValuationState.UNAVAILABLE
    score: float | None = None
    confidence: float = 0.0
    coverage: float = 0.0
    metrics: Mapping[str, ValuationMetric] = field(default_factory=dict)
    context: Mapping = field(default_factory=dict)
    interpretation: Mapping = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    unavailable_reasons: tuple[str, ...] = ()
    price: PriceReference | None = None
    fundamentals_as_of: datetime | None = None
    source: str | None = None
    decision_eligible: bool = False
    decision_ineligibility_reasons: tuple[str, ...] = ()
    share_basis_comparability: Mapping = field(default_factory=dict)
    company_type: CompanyFinancialType = CompanyFinancialType.UNKNOWN
    company_type_source: str | None = None
    company_type_available_at: datetime | None = None
