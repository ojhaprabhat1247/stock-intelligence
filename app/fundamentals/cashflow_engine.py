from __future__ import annotations

from typing import Optional

from app.fundamentals.metrics import (
    cagr,
    cfo_to_pat,
    free_cash_flow,
    percentage_growth,
)
from app.fundamentals.models import (
    CashFlowMetrics,
    FinancialPeriod,
    FundamentalHistory,
)


def _value(
    period: FinancialPeriod,
    metric: str,
) -> Optional[float]:
    value = getattr(period, metric, None)

    if value is None:
        return None

    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _latest_growth(
    periods: tuple[FinancialPeriod, ...],
    metric: str,
) -> Optional[float]:

    if len(periods) < 2:
        return None

    return percentage_growth(
        _value(periods[-2], metric),
        _value(periods[-1], metric),
    )


def _historical_cagr(
    periods: tuple[FinancialPeriod, ...],
    metric: str,
    years: int,
) -> Optional[float]:

    required = years + 1

    if len(periods) < required:
        return None

    return cagr(
        start_value=_value(periods[-required], metric),
        end_value=_value(periods[-1], metric),
        years=years,
    )


def _fcf_for_period(
    period: FinancialPeriod,
) -> Optional[float]:

    return free_cash_flow(
        cfo=_value(period, "cfo"),
        capex=_value(period, "capex"),
    )


def _trend_from_values(
    values: list[Optional[float]],
) -> str:
    """
    Generic direction detector.

    Focuses on recent direction instead of treating
    one historical number as the full story.
    """

    clean = [
        value
        for value in values
        if value is not None
    ]

    if len(clean) < 2:
        return "UNKNOWN"

    recent = clean[-1]
    previous = clean[-2]

    if recent > 0 and previous <= 0:
        return "TURNING_POSITIVE"

    if recent < 0 and previous >= 0:
        return "DETERIORATING"

    if len(clean) >= 3:
        a, b, c = clean[-3:]

        if c > b > a:
            return "IMPROVING"

        if c < b < a:
            return "DETERIORATING"

    if recent > previous:
        return "IMPROVING"

    if recent < previous:
        return "SLOWING"

    return "STABLE"


def _profit_quality(
    latest_cfo: Optional[float],
    latest_pat: Optional[float],
    latest_fcf: Optional[float],
    conversion: Optional[float],
) -> tuple[str, tuple[str, ...]]:

    warnings: list[str] = []

    if latest_cfo is None:
        warnings.append("CFO data unavailable")

    if latest_pat is None:
        warnings.append("PAT data unavailable")

    if latest_cfo is not None and latest_cfo < 0:
        warnings.append("Operating cash flow is negative")

    if latest_fcf is not None and latest_fcf < 0:
        warnings.append("Free cash flow is negative")

    if (
        latest_pat is not None
        and latest_pat > 0
        and latest_cfo is not None
        and latest_cfo <= 0
    ):
        warnings.append(
            "Positive accounting profit is not supported by "
            "positive operating cash flow"
        )

    if conversion is not None:
        if conversion < 0.5:
            warnings.append(
                "Very weak cash conversion relative to PAT"
            )
            return "WEAK", tuple(warnings)

        if conversion < 0.8:
            warnings.append(
                "Cash conversion is below PAT"
            )
            return "MODERATE", tuple(warnings)

        if conversion >= 1.0:
            return "STRONG", tuple(warnings)

        return "ACCEPTABLE", tuple(warnings)

    if latest_cfo is not None and latest_cfo < 0:
        return "WEAK", tuple(warnings)

    return "UNKNOWN", tuple(warnings)


def build_cashflow_metrics(
    history: FundamentalHistory,
) -> CashFlowMetrics:

    annual = history.annual

    if not annual:
        return CashFlowMetrics(
            warnings=("Annual cash-flow data unavailable",)
        )

    latest = annual[-1]

    latest_cfo = _value(latest, "cfo")
    latest_capex = _value(latest, "capex")
    latest_pat = _value(latest, "pat")

    latest_fcf = free_cash_flow(
        cfo=latest_cfo,
        capex=latest_capex,
    )

    conversion = cfo_to_pat(
        cfo=latest_cfo,
        pat=latest_pat,
    )

    cfo_1y = _latest_growth(
        annual,
        "cfo",
    )

    cfo_2y = _historical_cagr(
        annual,
        "cfo",
        2,
    )

    cfo_3y = _historical_cagr(
        annual,
        "cfo",
        3,
    )

    cfo_5y = _historical_cagr(
        annual,
        "cfo",
        5,
    )

    receivables_growth = _latest_growth(
        annual,
        "receivables",
    )

    inventory_growth = _latest_growth(
        annual,
        "inventory",
    )

    revenue_growth = _latest_growth(
        annual,
        "revenue",
    )

    cfo_values = [
        _value(period, "cfo")
        for period in annual
    ]

    fcf_values = [
        _fcf_for_period(period)
        for period in annual
    ]

    cfo_trend = _trend_from_values(
        cfo_values
    )

    fcf_trend = _trend_from_values(
        fcf_values
    )

    quality, quality_warnings = _profit_quality(
        latest_cfo=latest_cfo,
        latest_pat=latest_pat,
        latest_fcf=latest_fcf,
        conversion=conversion,
    )

    warnings = list(quality_warnings)

    # Working-capital deterioration can make reported
    # earnings less attractive even while PAT is growing.
    #
    # The 15 percentage-point gap is an initial deterministic
    # feature rule. It must later be calibrated by sector and
    # historical outcome testing.
    if (
        receivables_growth is not None
        and revenue_growth is not None
        and receivables_growth > revenue_growth + 15
    ):
        warnings.append(
            "Receivables are growing materially faster "
            "than revenue"
        )

    if (
        inventory_growth is not None
        and revenue_growth is not None
        and inventory_growth > revenue_growth + 15
    ):
        warnings.append(
            "Inventory is growing materially faster "
            "than revenue"
        )

    if (
        latest_pat is not None
        and latest_pat > 0
        and cfo_trend == "DETERIORATING"
    ):
        warnings.append(
            "Profit remains positive while operating "
            "cash-flow trend is deteriorating"
        )

    return CashFlowMetrics(
        cfo=latest_cfo,
        capex=latest_capex,
        free_cash_flow=latest_fcf,
        cfo_to_pat=conversion,

        cfo_1y_growth=cfo_1y,
        cfo_2y_cagr=cfo_2y,
        cfo_3y_cagr=cfo_3y,
        cfo_5y_cagr=cfo_5y,

        receivables_growth=receivables_growth,
        inventory_growth=inventory_growth,

        cfo_trend=cfo_trend,
        fcf_trend=fcf_trend,

        profit_quality=quality,

        warnings=tuple(warnings),
    )