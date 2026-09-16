from __future__ import annotations

from math import isfinite
from typing import Optional


Number = int | float


def _valid_number(value: object) -> bool:
    """Return True only for finite numeric values."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and isfinite(float(value))
    )


def safe_float(value: object) -> Optional[float]:
    """Convert a valid finite number to float."""
    if not _valid_number(value):
        return None

    return float(value)


def percentage_growth(
    old_value: Optional[Number],
    new_value: Optional[Number],
) -> Optional[float]:
    """
    Calculate percentage growth.

    Formula:
        ((new - old) / abs(old)) * 100

    Returns None when calculation is not meaningful.
    """

    old = safe_float(old_value)
    new = safe_float(new_value)

    if old is None or new is None:
        return None

    if old == 0:
        return None

    return ((new - old) / abs(old)) * 100.0


def cagr(
    start_value: Optional[Number],
    end_value: Optional[Number],
    years: int,
) -> Optional[float]:
    """
    Calculate Compound Annual Growth Rate.

    Formula:
        ((end / start) ** (1 / years) - 1) * 100

    CAGR is intentionally not calculated when:
    - years <= 0
    - start/end values are missing
    - start value <= 0
    - end value < 0

    Negative/zero business metrics require separate interpretation
    instead of forcing a misleading CAGR.
    """

    start = safe_float(start_value)
    end = safe_float(end_value)

    if start is None or end is None:
        return None

    if not isinstance(years, int) or isinstance(years, bool):
        return None

    if years <= 0:
        return None

    if start <= 0:
        return None

    if end < 0:
        return None

    return ((end / start) ** (1.0 / years) - 1.0) * 100.0


def margin(
    profit: Optional[Number],
    revenue: Optional[Number],
) -> Optional[float]:
    """
    Calculate margin percentage.

    Example:
        EBITDA margin = EBITDA / Revenue * 100
    """

    profit_value = safe_float(profit)
    revenue_value = safe_float(revenue)

    if profit_value is None or revenue_value is None:
        return None

    if revenue_value <= 0:
        return None

    return (profit_value / revenue_value) * 100.0


def ratio(
    numerator: Optional[Number],
    denominator: Optional[Number],
) -> Optional[float]:
    """Safely calculate a general ratio."""

    num = safe_float(numerator)
    den = safe_float(denominator)

    if num is None or den is None:
        return None

    if den == 0:
        return None

    return num / den


def debt_to_equity(
    total_debt: Optional[Number],
    total_equity: Optional[Number],
) -> Optional[float]:
    """Calculate Debt / Equity."""

    debt = safe_float(total_debt)
    equity = safe_float(total_equity)

    if debt is None or equity is None:
        return None

    if equity <= 0:
        return None

    return debt / equity


def net_debt(
    total_debt: Optional[Number],
    cash: Optional[Number],
) -> Optional[float]:
    """Calculate Total Debt - Cash."""

    debt = safe_float(total_debt)
    cash_value = safe_float(cash)

    if debt is None or cash_value is None:
        return None

    return debt - cash_value


def interest_coverage(
    ebit: Optional[Number],
    interest_expense: Optional[Number],
) -> Optional[float]:
    """Calculate EBIT / Interest Expense."""

    ebit_value = safe_float(ebit)
    interest = safe_float(interest_expense)

    if ebit_value is None or interest is None:
        return None

    if interest <= 0:
        return None

    return ebit_value / interest


def free_cash_flow(
    cfo: Optional[Number],
    capex: Optional[Number],
) -> Optional[float]:
    """
    Calculate Free Cash Flow.

    Convention used by this project:
        FCF = CFO - Capex

    capex should be supplied as a positive cash-outflow magnitude.
    """

    cfo_value = safe_float(cfo)
    capex_value = safe_float(capex)

    if cfo_value is None or capex_value is None:
        return None

    if capex_value < 0:
        return None

    return cfo_value - capex_value


def cfo_to_pat(
    cfo: Optional[Number],
    pat: Optional[Number],
) -> Optional[float]:
    """
    Calculate CFO / PAT.

    Useful for evaluating how well accounting profit
    is supported by operating cash flow.
    """

    cfo_value = safe_float(cfo)
    pat_value = safe_float(pat)

    if cfo_value is None or pat_value is None:
        return None

    if pat_value <= 0:
        return None

    return cfo_value / pat_value


def average(values: list[Optional[Number]]) -> Optional[float]:
    """Average only valid finite numbers."""

    valid_values = [
        float(value)
        for value in values
        if _valid_number(value)
    ]

    if not valid_values:
        return None

    return sum(valid_values) / len(valid_values)