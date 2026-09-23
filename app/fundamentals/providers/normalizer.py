from __future__ import annotations

import math
from datetime import date, datetime
from typing import Any

from app.fundamentals.models import CompanyFinancialType, FundamentalHistory, FinancialPeriod
from app.fundamentals.providers.base import FundamentalDataValidationError
from app.fundamentals.providers.schemas import (
    RawFinancialPeriod,
    RawFundamentalPayload,
)
from app.fundamentals.providers.validator import validate_fundamental_history


_NULL_STRINGS = {
    "",
    "-",
    "--",
    "na",
    "n/a",
    "nm",
    "null",
    "none",
    "not available",
}


def normalize_financial_number(value: Any) -> float | None:
    if value is None:
        return None

    if isinstance(value, bool):
        raise FundamentalDataValidationError(
            "boolean cannot be used as financial number"
        )

    if isinstance(value, (int, float)):
        number = float(value)

        if not math.isfinite(number):
            raise FundamentalDataValidationError(
                "financial number must be finite"
            )

        return number

    if not isinstance(value, str):
        raise FundamentalDataValidationError(
            f"unsupported financial number type: {type(value).__name__}"
        )

    cleaned = value.strip()

    if cleaned.lower() in _NULL_STRINGS:
        return None

    negative = False

    if cleaned.startswith("(") and cleaned.endswith(")"):
        negative = True
        cleaned = cleaned[1:-1].strip()

    cleaned = (
        cleaned.replace(",", "")
        .replace("₹", "")
        .replace("â‚¹", "")
        .replace("Ã¢â€šÂ¹", "")
        .replace("Rs.", "")
        .replace("Rs", "")
        .replace("INR", "")
        .strip()
    )

    if cleaned.endswith("%"):
        cleaned = cleaned[:-1].strip()

    if not cleaned:
        return None

    try:
        number = float(cleaned)
    except ValueError as exc:
        raise FundamentalDataValidationError(
            f"invalid financial number: {value!r}"
        ) from exc

    if negative:
        number = -number

    if not math.isfinite(number):
        raise FundamentalDataValidationError(
            "financial number must be finite"
        )

    return number


def normalize_source_timestamp(value: Any) -> datetime | None:
    if value is None:
        return None

    if isinstance(value, datetime):
        return value

    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time())

    if not isinstance(value, str):
        raise FundamentalDataValidationError(
            "source timestamp must be datetime, date, string or None"
        )

    cleaned = value.strip()

    if not cleaned:
        return None

    formats = (
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
        "%d-%b-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M:%S",
        "%Y-%m-%d",
        "%d-%b-%Y",
        "%d-%m-%Y",
    )

    iso_candidate = cleaned.replace("Z", "+00:00")

    try:
        return datetime.fromisoformat(iso_candidate)
    except ValueError:
        pass

    for fmt in formats:
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue

    raise FundamentalDataValidationError(
        f"unsupported source timestamp: {value!r}"
    )


def _normalize_period(raw: RawFinancialPeriod) -> FinancialPeriod:
    if not isinstance(raw, RawFinancialPeriod):
        raise FundamentalDataValidationError(
            "raw period must be RawFinancialPeriod"
        )

    period = raw.period.strip() if isinstance(raw.period, str) else ""

    if not period:
        raise FundamentalDataValidationError(
            "raw financial period cannot be empty"
        )

    return FinancialPeriod(
        period=period,
        revenue=normalize_financial_number(raw.revenue),
        ebitda=normalize_financial_number(raw.ebitda),
        ebit=normalize_financial_number(raw.ebit),
        ebitda_provenance=(str(raw.ebitda_provenance).strip() if raw.ebitda_provenance is not None else None),
        ebit_provenance=(str(raw.ebit_provenance).strip() if raw.ebit_provenance is not None else None),
        pbt=normalize_financial_number(raw.pbt),
        pat=normalize_financial_number(raw.pat),
        adjusted_pat=normalize_financial_number(raw.adjusted_pat),
        tax_expense=normalize_financial_number(raw.tax_expense),
        exceptional_items=normalize_financial_number(raw.exceptional_items),
        eps=normalize_financial_number(raw.eps),
        total_assets=normalize_financial_number(raw.total_assets),
        total_equity=normalize_financial_number(raw.total_equity),
        total_debt=normalize_financial_number(raw.total_debt),
        cash=normalize_financial_number(raw.cash),
        cfo=normalize_financial_number(raw.cfo),
        capex=normalize_financial_number(raw.capex),
        receivables=normalize_financial_number(raw.receivables),
        inventory=normalize_financial_number(raw.inventory),
        roe=normalize_financial_number(raw.roe),
        roce=normalize_financial_number(raw.roce),
        interest_expense=normalize_financial_number(raw.interest_expense),
        metadata=dict(raw.metadata),
    )


def normalize_fundamental_payload(
    payload: RawFundamentalPayload,
) -> FundamentalHistory:
    if not isinstance(payload, RawFundamentalPayload):
        raise FundamentalDataValidationError(
            "payload must be RawFundamentalPayload"
        )

    if not isinstance(payload.symbol, str) or not payload.symbol.strip():
        raise FundamentalDataValidationError(
            "payload symbol cannot be empty"
        )

    if not isinstance(payload.source, str) or not payload.source.strip():
        raise FundamentalDataValidationError(
            "payload source cannot be empty"
        )

    annual = tuple(_normalize_period(item) for item in payload.annual)
    quarterly = tuple(_normalize_period(item) for item in payload.quarterly)

    try:
        company_type = CompanyFinancialType(payload.company_type)
    except (ValueError, TypeError):
        company_type = CompanyFinancialType.UNKNOWN

    history = FundamentalHistory(
        symbol=payload.symbol.strip().upper(),
        annual=annual,
        quarterly=quarterly,
        source=payload.source.strip(),
        source_timestamp=normalize_source_timestamp(
            payload.source_timestamp
        ),
        company_type=company_type,
        company_type_source=payload.company_type_source,
        company_type_available_at=normalize_source_timestamp(payload.company_type_available_at),
    )

    return validate_fundamental_history(history)
