from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping


class CompanyFinancialType(str, Enum):
    GENERAL = "GENERAL"
    BANK = "BANK"
    NBFC = "NBFC"
    LIFE_INSURANCE = "LIFE_INSURANCE"
    GENERAL_INSURANCE = "GENERAL_INSURANCE"
    REIT_INVIT = "REIT_INVIT"
    UNKNOWN = "UNKNOWN"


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


@dataclass(frozen=True)
class RawFundamentalPayload:
    symbol: str

    annual: tuple[RawFinancialPeriod, ...] = ()
    quarterly: tuple[RawFinancialPeriod, ...] = ()

    source: str = "NSE"
    source_timestamp: Any = None

    company_type: CompanyFinancialType = CompanyFinancialType.UNKNOWN

    raw_data: Mapping[str, Any] | None = None
