from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping
from app.fundamentals.models import CompanyFinancialType


@dataclass(frozen=True)
class RawFinancialPeriod:
    period: str

    revenue: Any = None
    ebitda: Any = None
    ebit: Any = None
    ebitda_provenance: Any = None
    ebit_provenance: Any = None
    pbt: Any = None
    pat: Any = None
    adjusted_pat: Any = None
    tax_expense: Any = None
    exceptional_items: Any = None
    eps: Any = None

    total_assets: Any = None
    total_equity: Any = None
    total_debt: Any = None
    cash: Any = None

    cfo: Any = None
    capex: Any = None

    receivables: Any = None
    inventory: Any = None

    roe: Any = None
    roce: Any = None
    interest_expense: Any = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RawFundamentalPayload:
    symbol: str

    annual: tuple[RawFinancialPeriod, ...] = ()
    quarterly: tuple[RawFinancialPeriod, ...] = ()

    source: str = "NSE"
    source_timestamp: Any = None

    company_type: CompanyFinancialType = CompanyFinancialType.UNKNOWN

    raw_data: Mapping[str, Any] | None = None
    company_type_source: str | None = None
    company_type_available_at: Any = None
