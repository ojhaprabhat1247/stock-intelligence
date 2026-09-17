from __future__ import annotations

import math

from app.fundamentals.models import FundamentalHistory, FinancialPeriod
from app.fundamentals.providers.base import FundamentalDataValidationError


def _validate_number(value: object, field_name: str) -> None:
    if value is None:
        return

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise FundamentalDataValidationError(
            f"{field_name} must be numeric or None"
        )

    if not math.isfinite(float(value)):
        raise FundamentalDataValidationError(
            f"{field_name} must be finite"
        )


def _validate_period(period: FinancialPeriod, location: str) -> None:
    if not isinstance(period, FinancialPeriod):
        raise FundamentalDataValidationError(
            f"{location} must contain FinancialPeriod objects"
        )

    if not isinstance(period.period, str) or not period.period.strip():
        raise FundamentalDataValidationError(
            f"{location}.period cannot be empty"
        )

    numeric_fields = (
        "revenue",
        "ebitda",
        "ebit",
        "pat",
        "eps",
        "total_assets",
        "total_equity",
        "total_debt",
        "cash",
        "cfo",
        "capex",
        "receivables",
        "inventory",
        "roe",
        "roce",
        "interest_expense",
    )

    for field_name in numeric_fields:
        _validate_number(
            getattr(period, field_name),
            f"{location}.{field_name}",
        )

    non_negative_fields = (
        "revenue",
        "total_assets",
        "total_debt",
        "cash",
        "capex",
        "receivables",
        "inventory",
        "interest_expense",
    )

    for field_name in non_negative_fields:
        value = getattr(period, field_name)

        if value is not None and float(value) < 0:
            raise FundamentalDataValidationError(
                f"{location}.{field_name} cannot be negative"
            )


def _validate_period_collection(
    periods: tuple[FinancialPeriod, ...],
    collection_name: str,
) -> None:
    if not isinstance(periods, tuple):
        raise FundamentalDataValidationError(
            f"{collection_name} must be a tuple"
        )

    seen_periods: set[str] = set()

    for index, period in enumerate(periods):
        location = f"{collection_name}[{index}]"

        _validate_period(period, location)

        period_key = period.period.strip()

        if period_key in seen_periods:
            raise FundamentalDataValidationError(
                f"duplicate {collection_name} period: {period_key}"
            )

        seen_periods.add(period_key)


def validate_fundamental_history(
    history: FundamentalHistory,
) -> FundamentalHistory:
    """
    Validate normalized fundamental history.

    Missing financial values are allowed because unavailable data must remain
    missing rather than being silently converted to zero.
    """

    if not isinstance(history, FundamentalHistory):
        raise FundamentalDataValidationError(
            "history must be a FundamentalHistory"
        )

    if not isinstance(history.symbol, str) or not history.symbol.strip():
        raise FundamentalDataValidationError(
            "history symbol cannot be empty"
        )

    _validate_period_collection(history.annual, "annual")
    _validate_period_collection(history.quarterly, "quarterly")

    if not history.annual and not history.quarterly:
        raise FundamentalDataValidationError(
            "fundamental history contains no financial periods"
        )

    if not isinstance(history.source, str) or not history.source.strip():
        raise FundamentalDataValidationError(
            "fundamental history source cannot be empty"
        )

    return history