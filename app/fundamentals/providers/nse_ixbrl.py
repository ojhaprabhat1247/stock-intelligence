from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime

from bs4 import BeautifulSoup

from app.fundamentals.providers.base import (
    FundamentalDataValidationError,
)
from app.fundamentals.providers.normalizer import (
    normalize_financial_number,
)
from app.fundamentals.providers.schemas import (
    RawFinancialPeriod,
)


class NSEIXBRLParseError(FundamentalDataValidationError):
    pass


@dataclass(frozen=True)
class ParsedNSEFiling:
    symbol: str
    nature: str
    end_date: date
    source_timestamp: datetime | None
    quarterly: RawFinancialPeriod
    annual: RawFinancialPeriod | None
    source_url: str
    unit: str


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def _canon(value: str) -> str:
    value = _clean(value).lower()

    value = re.sub(
        r"[^a-z0-9]+",
        " ",
        value,
    )

    return " ".join(value.split())


def _rows_from_html(
    html: str,
) -> list[list[str]]:
    soup = BeautifulSoup(html, "html.parser")

    rows: list[list[str]] = []

    for tr in soup.find_all("tr"):
        cells = [
            _clean(cell.get_text(" ", strip=True))
            for cell in tr.find_all(["th", "td"])
        ]

        cells = [cell for cell in cells if cell != ""]

        if len(cells) >= 2:
            rows.append(cells)

    return rows


def _full_text(html: str) -> str:
    return _clean(
        BeautifulSoup(
            html,
            "html.parser",
        ).get_text(" ", strip=True)
    )


def _money_factor(
    html: str,
) -> tuple[float, str]:
    text = _full_text(html).lower()

    if "amount in (lakhs)" in text:
        return 0.01, "INR_CRORE"

    if "amount in lakhs" in text:
        return 0.01, "INR_CRORE"

    if "amount in (crores)" in text:
        return 1.0, "INR_CRORE"

    if "amount in crores" in text:
        return 1.0, "INR_CRORE"

    if "amount in (millions)" in text:
        return 0.1, "INR_CRORE"

    if "in actuals" in text:
        return 0.0000001, "INR_CRORE"

    raise NSEIXBRLParseError(
        "Unable to determine NSE filing monetary unit"
    )


def _find_row(
    rows: list[list[str]],
    labels: tuple[str, ...],
) -> tuple[list[str], int] | None:
    targets = {_canon(label) for label in labels}

    for row in rows:
        for index, cell in enumerate(row[:-1]):
            if _canon(cell) in targets:
                return row, index

    return None


def _text_value(
    rows: list[list[str]],
    *labels: str,
) -> str | None:
    match = _find_row(rows, labels)

    if match is None:
        return None

    row, index = match

    for value in row[index + 1 :]:
        cleaned = _clean(value)

        if cleaned:
            return cleaned

    return None


def _numbers_after_label(
    rows: list[list[str]],
    labels: tuple[str, ...],
) -> list[float]:
    match = _find_row(rows, labels)

    if match is None:
        return []

    row, index = match
    result: list[float] = []

    for value in row[index + 1 :]:
        try:
            number = normalize_financial_number(value)
        except FundamentalDataValidationError:
            continue

        if number is not None:
            result.append(number)

    return result


def _money_values(
    rows: list[list[str]],
    factor: float,
    *labels: str,
) -> list[float]:
    return [
        value * factor
        for value in _numbers_after_label(
            rows,
            labels,
        )
    ]


def _plain_values(
    rows: list[list[str]],
    *labels: str,
) -> list[float]:
    return _numbers_after_label(
        rows,
        labels,
    )


def _value_at(
    values: list[float],
    index: int,
) -> float | None:
    if len(values) <= index:
        return None

    return values[index]


def _parse_date(
    value: str | None,
) -> date | None:
    if not value:
        return None

    cleaned = _clean(value)

    formats = (
        "%d-%m-%Y",
        "%d-%b-%Y",
        "%d-%B-%Y",
        "%d/%m/%Y",
        "%Y-%m-%d",
    )

    for fmt in formats:
        try:
            return datetime.strptime(
                cleaned,
                fmt,
            ).date()
        except ValueError:
            continue

    match = re.search(
        r"\b\d{1,2}[-/][A-Za-z]{3,9}[-/]\d{4}\b"
        r"|\b\d{1,2}[-/]\d{1,2}[-/]\d{4}\b"
        r"|\b\d{4}-\d{1,2}-\d{1,2}\b",
        cleaned,
    )

    if match:
        return _parse_date(match.group(0))

    return None


def _parse_datetime(
    value: str | None,
) -> datetime | None:
    if not value:
        return None

    cleaned = _clean(value)

    formats = (
        "%d-%m-%Y %H:%M:%S",
        "%d-%b-%Y %H:%M:%S",
        "%d-%B-%Y %H:%M:%S",
        "%d/%m/%Y %H:%M:%S",
    )

    for fmt in formats:
        try:
            return datetime.strptime(
                cleaned,
                fmt,
            )
        except ValueError:
            continue

    parsed_date = _parse_date(cleaned)

    if parsed_date:
        return datetime.combine(
            parsed_date,
            datetime.min.time(),
        )

    return None


def _date_values_after_label(
    rows: list[list[str]],
    *labels: str,
) -> list[date]:
    match = _find_row(
        rows,
        labels,
    )

    if match is None:
        return []

    row, index = match

    values: list[date] = []

    for raw in row[index + 1 :]:
        parsed = _parse_date(raw)

        if parsed:
            values.append(parsed)

    return values


def _quarter_period(
    end_date: date,
) -> str:
    if end_date.month == 6:
        quarter = 1
        fy = end_date.year + 1

    elif end_date.month == 9:
        quarter = 2
        fy = end_date.year + 1

    elif end_date.month == 12:
        quarter = 3
        fy = end_date.year + 1

    elif end_date.month == 3:
        quarter = 4
        fy = end_date.year

    else:
        raise NSEIXBRLParseError(
            f"Unsupported Indian financial quarter end: "
            f"{end_date}"
        )

    return f"Q{quarter}FY{fy}"


def _annual_period(
    end_date: date,
) -> str:
    return f"FY{end_date.year}"


def _sum_optional(
    *values: float | None,
) -> float | None:
    present = [
        value
        for value in values
        if value is not None
    ]

    if not present:
        return None

    return sum(present)


def _metric_pair(
    rows: list[list[str]],
    factor: float,
    *labels: str,
) -> tuple[float | None, float | None]:
    values = _money_values(
        rows,
        factor,
        *labels,
    )

    return (
        _value_at(values, 0),
        _value_at(values, 1),
    )


def _plain_pair(
    rows: list[list[str]],
    *labels: str,
) -> tuple[float | None, float | None]:
    values = _plain_values(
        rows,
        *labels,
    )

    return (
        _value_at(values, 0),
        _value_at(values, 1),
    )


def parse_nse_ixbrl(
    html: str,
    source_url: str,
) -> ParsedNSEFiling:
    if not isinstance(html, str) or len(html.strip()) < 100:
        raise NSEIXBRLParseError(
            "NSE filing HTML is empty or incomplete"
        )

    rows = _rows_from_html(html)

    if not rows:
        raise NSEIXBRLParseError(
            "No financial tables found in NSE filing"
        )

    factor, unit = _money_factor(html)

    symbol = _text_value(
        rows,
        "NSE Symbol",
    )

    if not symbol:
        raise NSEIXBRLParseError(
            "NSE symbol missing from filing"
        )

    symbol = symbol.strip().upper()

    nature_raw = _text_value(
        rows,
        "Nature of report standalone or consolidated",
    )

    nature = (
        nature_raw.strip().upper()
        if nature_raw
        else "UNKNOWN"
    )

    end_dates = _date_values_after_label(
        rows,
        "Date of end of reporting period",
    )

    if not end_dates:
        raise NSEIXBRLParseError(
            "Reporting period end date missing"
        )

    end_date = end_dates[0]

    revenue_q, revenue_ytd = _metric_pair(
        rows,
        factor,
        "Revenue from operations",
    )

    pbt_q, pbt_ytd = _metric_pair(
        rows,
        factor,
        "Total profit before tax",
        "Profit before tax",
    )

    finance_q, finance_ytd = _metric_pair(
        rows,
        factor,
        "Finance costs",
        "Finance cost",
    )

    depreciation_q, depreciation_ytd = _metric_pair(
        rows,
        factor,
        "Depreciation, depletion and amortisation expense",
        "Depreciation and amortisation expense",
        "Depreciation expense",
    )

    if "CONSOLIDATED" in nature:
        pat_q, pat_ytd = _metric_pair(
            rows,
            factor,
            "Profit or loss, attributable to owners of parent",
            "Total profit (loss) for period",
            "Net Profit Loss for the period from continuing operations",
        )
    else:
        pat_q, pat_ytd = _metric_pair(
            rows,
            factor,
            "Total profit (loss) for period",
            "Net Profit Loss for the period from continuing operations",
            "Profit for the period",
        )
        
    tax_q, tax_ytd = _metric_pair(
        rows,
        factor,
        "Tax expense",
        "Total tax expense",
        "Income tax expense",
    )

    exceptional_q, exceptional_ytd = _metric_pair(
        rows,
        factor,
        "Exceptional items",
        "Exceptional item",
        "Exceptional items before tax",
        "Exceptional item before tax",
    )
    
    
    # Do not fabricate adjusted PAT here. NSE filings can report exceptional
# Do not fabricate adjusted PAT here. NSE filings can report exceptional
    # items with different sign conventions and either pre-tax or post-tax
    # semantics. Preserve the verified raw components and keep adjusted PAT
    # unavailable until the filing semantics are explicitly known.
    adjusted_pat_q = None
    adjusted_pat_ytd = None

    eps_q, eps_ytd = _plain_pair(
        rows,
        "Basic earnings (loss) per share from continuing "
        "and discontinued operations",
        "Basic earnings (loss) per share from continuing operations",
        "Basic earnings per share",
    )

    ebit_q = _sum_optional(
        pbt_q,
        finance_q,
    )

    ebit_ytd = _sum_optional(
        pbt_ytd,
        finance_ytd,
    )

    ebitda_q = _sum_optional(
        ebit_q,
        depreciation_q,
    )

    ebitda_ytd = _sum_optional(
        ebit_ytd,
        depreciation_ytd,
    )

    total_assets = _value_at(
        _money_values(
            rows,
            factor,
            "Total assets",
        ),
        0,
    )

    total_equity = _value_at(
        _money_values(
            rows,
            factor,
            "Total equity",
        ),
        0,
    )

    debt_non_current = _value_at(
        _money_values(
            rows,
            factor,
            "Borrowings, non-current",
        ),
        0,
    )

    debt_current = _value_at(
        _money_values(
            rows,
            factor,
            "Borrowings, current",
        ),
        0,
    )

    total_debt = _sum_optional(
        debt_non_current,
        debt_current,
    )

    cash = _value_at(
        _money_values(
            rows,
            factor,
            "Cash and cash equivalents",
            "Cash and cash equivalents cash flow statement "
            "at end of period",
        ),
        0,
    )

    receivables_current = _value_at(
        _money_values(
            rows,
            factor,
            "Trade receivables, current",
        ),
        0,
    )

    receivables_non_current = _value_at(
        _money_values(
            rows,
            factor,
            "Trade receivables, non-current",
        ),
        0,
    )

    receivables = _sum_optional(
        receivables_current,
        receivables_non_current,
    )

    inventory = _value_at(
        _money_values(
            rows,
            factor,
            "Inventories",
        ),
        0,
    )

    cfo = _value_at(
        _money_values(
            rows,
            factor,
            "Net cash flows from (used in) operating activities",
        ),
        0,
    )

    ppe_purchase = _value_at(
        _money_values(
            rows,
            factor,
            "Purchase of property, plant and equipment",
        ),
        0,
    )

    intangible_purchase = _value_at(
        _money_values(
            rows,
            factor,
            "Purchase of intangible assets",
        ),
        0,
    )

    investment_property_purchase = _value_at(
        _money_values(
            rows,
            factor,
            "Purchase of investment property",
        ),
        0,
    )

    capex = _sum_optional(
        abs(ppe_purchase)
        if ppe_purchase is not None
        else None,
        abs(intangible_purchase)
        if intangible_purchase is not None
        else None,
        abs(investment_property_purchase)
        if investment_property_purchase is not None
        else None,
    )

    quarterly = RawFinancialPeriod(
        period=_quarter_period(end_date),
        revenue=revenue_q,
        ebitda=ebitda_q,
        ebit=ebit_q,
        ebitda_provenance=(
            "DERIVED_PBT_PLUS_FINANCE_COST_PLUS_DEPRECIATION"
            if ebitda_q is not None else None
        ),
        ebit_provenance=(
            "DERIVED_PBT_PLUS_FINANCE_COST"
            if ebit_q is not None else None
        ),
        pbt=pbt_q,
        pat=pat_q,
        adjusted_pat=adjusted_pat_q,
        tax_expense=tax_q,
        exceptional_items=exceptional_q,
        eps=eps_q,
        interest_expense=finance_q,
    )

    reporting_quarter = (
        _text_value(
            rows,
            "Reporting Quarter",
        )
        or ""
    ).lower()

    annual: RawFinancialPeriod | None = None

    is_year_end = (
        end_date.month == 3
        and (
            "fourth" in reporting_quarter
            or revenue_ytd is not None
        )
    )

    if is_year_end:
        annual = RawFinancialPeriod(
            period=_annual_period(end_date),
            revenue=revenue_ytd,
            ebitda=ebitda_ytd,
            ebit=ebit_ytd,
            ebitda_provenance=(
                "DERIVED_PBT_PLUS_FINANCE_COST_PLUS_DEPRECIATION"
                if ebitda_ytd is not None else None
            ),
            ebit_provenance=(
                "DERIVED_PBT_PLUS_FINANCE_COST"
                if ebit_ytd is not None else None
            ),
            pbt=pbt_ytd,
            pat=pat_ytd,
            adjusted_pat=adjusted_pat_ytd,
            tax_expense=tax_ytd,
            exceptional_items=exceptional_ytd,
            eps=eps_ytd,
            total_assets=total_assets,
            total_equity=total_equity,
            total_debt=total_debt,
            cash=cash,
            cfo=cfo,
            capex=capex,
            receivables=receivables,
            inventory=inventory,
            interest_expense=finance_ytd,
        )

    timestamp_text = _text_value(
        rows,
        "End date and time of board meeting",
    )

    if not timestamp_text:
        timestamp_text = _text_value(
            rows,
            "Date of board meeting when results were approved",
        )

    source_timestamp = _parse_datetime(
        timestamp_text
    )

    # Preserve period semantics for valuation without changing legacy numbers.
    # Keep missing columns in place: never shift YTD into the quarter slot.
    semantic_rows = [[_clean(cell.get_text(" ", strip=True)) for cell in tr.find_all(["th", "td"])]
                     for tr in BeautifulSoup(html, "html.parser").find_all("tr")]
    start_match = _find_row(semantic_rows, ("Date of start of reporting period",))
    starts = ([_parse_date(v) for v in start_match[0][start_match[1] + 1:]]
              if start_match else [])
    end_match = _find_row(semantic_rows, ("Date of end of reporting period",))
    ends = ([_parse_date(v) for v in end_match[0][end_match[1] + 1:]] if end_match else [])
    eps_match = _find_row(semantic_rows, (
        "Basic earnings (loss) per share from continuing and discontinued operations",
        "Basic earnings (loss) per share from continuing operations", "Basic earnings per share"))
    eps_cells = eps_match[0][eps_match[1] + 1:] if eps_match else []
    def period_metadata(index, eps):
        try:
            explicit_eps = normalize_financial_number(eps_cells[index])
        except (IndexError, FundamentalDataValidationError):
            explicit_eps = None
        return {"period_start": starts[index] if len(starts) > index else None,
                "period_end": ends[index] if len(ends) > index else None, "reporting_basis": nature,
                "currency": "INR", "monetary_unit": unit, "source_url": source_url,
                "eps_kind": "BASIC_REPORTED", "eps_scope": eps_match[0][eps_match[1]] if eps_match else None,
                "eps_verified": explicit_eps is not None and explicit_eps == eps,
                # No corporate-action/share-denominator reconciliation in this provider.
                "eps_comparable_basis": None}
    quarterly = replace(quarterly, metadata=period_metadata(0, quarterly.eps))
    if annual is not None:
        annual = replace(annual, metadata=period_metadata(1, annual.eps))

    if revenue_q is None and revenue_ytd is None:
        raise NSEIXBRLParseError(
            "Revenue could not be extracted from NSE filing"
        )

    return ParsedNSEFiling(
        symbol=symbol,
        nature=nature,
        end_date=end_date,
        source_timestamp=source_timestamp,
        quarterly=quarterly,
        annual=annual,
        source_url=source_url,
        unit=unit,
    )
