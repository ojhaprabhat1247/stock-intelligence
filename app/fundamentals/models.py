from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Mapping, Optional


class CompanyFinancialType(str, Enum):
    GENERAL = "GENERAL"
    BANK = "BANK"
    NBFC = "NBFC"
    LIFE_INSURANCE = "LIFE_INSURANCE"
    GENERAL_INSURANCE = "GENERAL_INSURANCE"
    REIT_INVIT = "REIT_INVIT"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class FinancialPeriod:
    period: str

    # Income statement
    revenue: Optional[float] = None
    ebitda: Optional[float] = None
    ebit: Optional[float] = None
    ebitda_provenance: Optional[str] = None
    ebit_provenance: Optional[str] = None
    pbt: Optional[float] = None
    pat: Optional[float] = None
    adjusted_pat: Optional[float] = None
    tax_expense: Optional[float] = None
    exceptional_items: Optional[float] = None
    eps: Optional[float] = None

    # Balance sheet
    total_assets: Optional[float] = None
    total_equity: Optional[float] = None
    total_debt: Optional[float] = None
    cash: Optional[float] = None

    # Cash flow
    cfo: Optional[float] = None
    capex: Optional[float] = None

    # Working capital
    receivables: Optional[float] = None
    inventory: Optional[float] = None

    # Quality / return metrics
    roe: Optional[float] = None
    roce: Optional[float] = None
    interest_expense: Optional[float] = None

    # Optional field-level provenance; legacy analyses do not consume it.
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class FundamentalHistory:
    """
    annual and quarterly must be ordered:
    oldest -> newest
    """

    symbol: str

    annual: tuple[FinancialPeriod, ...] = ()
    quarterly: tuple[FinancialPeriod, ...] = ()

    source: Optional[str] = None
    source_timestamp: Optional[datetime] = None
    company_type: CompanyFinancialType = CompanyFinancialType.UNKNOWN
    # Classification provenance is separate from financial publication time.
    company_type_source: Optional[str] = None
    company_type_available_at: Optional[datetime] = None


@dataclass(frozen=True)
class GrowthMetrics:
    # Revenue
    revenue_1y_growth: Optional[float] = None
    revenue_2y_cagr: Optional[float] = None
    revenue_3y_cagr: Optional[float] = None
    revenue_5y_cagr: Optional[float] = None

    # Profit
    pat_1y_growth: Optional[float] = None
    pat_2y_cagr: Optional[float] = None
    pat_3y_cagr: Optional[float] = None
    pat_5y_cagr: Optional[float] = None

    # EPS
    eps_1y_growth: Optional[float] = None
    eps_2y_cagr: Optional[float] = None
    eps_3y_cagr: Optional[float] = None
    eps_5y_cagr: Optional[float] = None

    # Recent quarterly movement
    quarterly_revenue_qoq: Optional[float] = None
    quarterly_pat_qoq: Optional[float] = None
    quarterly_eps_qoq: Optional[float] = None

    # Same-quarter YoY when enough quarters exist
    quarterly_revenue_yoy: Optional[float] = None
    quarterly_pat_yoy: Optional[float] = None
    quarterly_eps_yoy: Optional[float] = None

    # Direction
    revenue_trend: str = "UNKNOWN"
    pat_trend: str = "UNKNOWN"
    eps_trend: str = "UNKNOWN"

    acceleration: str = "UNKNOWN"


@dataclass(frozen=True)
class ProfitabilityMetrics:
    ebitda_margin: Optional[float] = None
    pat_margin: Optional[float] = None

    roe: Optional[float] = None
    roce: Optional[float] = None

    ebitda_margin_trend: str = "UNKNOWN"
    pat_margin_trend: str = "UNKNOWN"
    roe_trend: str = "UNKNOWN"
    roce_trend: str = "UNKNOWN"


@dataclass(frozen=True)
class BalanceSheetMetrics:
    debt_to_equity: Optional[float] = None
    net_debt: Optional[float] = None
    interest_coverage: Optional[float] = None

    debt_trend: str = "UNKNOWN"
    balance_sheet_trend: str = "UNKNOWN"


@dataclass(frozen=True)
class CashFlowMetrics:
    cfo: Optional[float] = None
    capex: Optional[float] = None
    free_cash_flow: Optional[float] = None
    cfo_to_pat: Optional[float] = None

    cfo_1y_growth: Optional[float] = None
    cfo_2y_cagr: Optional[float] = None
    cfo_3y_cagr: Optional[float] = None
    cfo_5y_cagr: Optional[float] = None

    receivables_growth: Optional[float] = None
    inventory_growth: Optional[float] = None

    cfo_trend: str = "UNKNOWN"
    fcf_trend: str = "UNKNOWN"

    profit_quality: str = "UNKNOWN"

    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class FundamentalTrajectory:
    """
    Direction of business fundamentals.

    Examples:
        RAPIDLY_IMPROVING
        IMPROVING
        STABLE
        DETERIORATING
        TURNAROUND
        UNKNOWN
    """

    overall: str = "UNKNOWN"

    revenue: str = "UNKNOWN"
    profit: str = "UNKNOWN"
    eps: str = "UNKNOWN"
    margins: str = "UNKNOWN"
    cashflow: str = "UNKNOWN"
    balance_sheet: str = "UNKNOWN"

    turnaround_detected: bool = False
    acceleration_detected: bool = False

    positive_signals: tuple[str, ...] = ()
    negative_signals: tuple[str, ...] = ()


@dataclass(frozen=True)
class FundamentalScore:
    """
    Fundamental quality is deliberately separate from
    stock opportunity / technical timing.
    """

    total_score: float = 0.0

    growth_score: float = 0.0
    profitability_score: float = 0.0
    balance_sheet_score: float = 0.0
    cashflow_score: float = 0.0
    trajectory_score: float = 0.0

    classification: str = "INSUFFICIENT_DATA"
    confidence: float = 0.0


@dataclass(frozen=True)
class FundamentalAnalysis:
    symbol: str

    growth: GrowthMetrics = field(
        default_factory=GrowthMetrics
    )

    profitability: ProfitabilityMetrics = field(
        default_factory=ProfitabilityMetrics
    )

    balance_sheet: BalanceSheetMetrics = field(
        default_factory=BalanceSheetMetrics
    )

    cashflow: CashFlowMetrics = field(
        default_factory=CashFlowMetrics
    )

    trajectory: FundamentalTrajectory = field(
        default_factory=FundamentalTrajectory
    )

    score: FundamentalScore = field(
        default_factory=FundamentalScore
    )

    # Human-readable independent view.
    fundamental_view: str = "INSUFFICIENT_DATA"

    warnings: tuple[str, ...] = ()

    source: Optional[str] = None
    source_timestamp: Optional[datetime] = None
