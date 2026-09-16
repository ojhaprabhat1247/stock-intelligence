from __future__ import annotations

from typing import Optional

from app.fundamentals.metrics import cagr, percentage_growth
from app.fundamentals.models import (
    FinancialPeriod,
    FundamentalHistory,
    GrowthMetrics,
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
    """
    Growth between latest two periods.
    """

    if len(periods) < 2:
        return None

    previous = _value(periods[-2], metric)
    latest = _value(periods[-1], metric)

    return percentage_growth(previous, latest)


def _historical_cagr(
    periods: tuple[FinancialPeriod, ...],
    metric: str,
    years: int,
) -> Optional[float]:
    """
    Calculate CAGR from annual observations.

    2Y CAGR -> 3 observations
    3Y CAGR -> 4 observations
    5Y CAGR -> 6 observations
    """

    required = years + 1

    if len(periods) < required:
        return None

    start = _value(periods[-required], metric)
    end = _value(periods[-1], metric)

    return cagr(
        start_value=start,
        end_value=end,
        years=years,
    )


def _quarterly_yoy(
    periods: tuple[FinancialPeriod, ...],
    metric: str,
) -> Optional[float]:
    """
    Compare latest quarter with the same quarter one year earlier.

    Requires at least five ordered quarterly observations:

        Q1 FY26
        Q2 FY26
        Q3 FY26
        Q4 FY26
        Q1 FY27

    Latest vs four quarters earlier.
    """

    if len(periods) < 5:
        return None

    previous_year = _value(periods[-5], metric)
    latest = _value(periods[-1], metric)

    return percentage_growth(
        previous_year,
        latest,
    )


def _direction(
    one_year: Optional[float],
    two_year: Optional[float],
    three_year: Optional[float],
    five_year: Optional[float],
    quarterly_yoy: Optional[float],
) -> str:
    """
    Describe fundamental growth direction.

    This is intentionally trajectory-oriented rather than
    treating one static ratio as the complete business story.
    """

    recent_values = [
        value
        for value in (
            one_year,
            two_year,
            three_year,
            quarterly_yoy,
        )
        if value is not None
    ]

    if not recent_values:
        return "UNKNOWN"

    recent_average = sum(recent_values) / len(recent_values)

    positive_count = sum(
        value > 0
        for value in recent_values
    )

    negative_count = sum(
        value < 0
        for value in recent_values
    )

    if (
        quarterly_yoy is not None
        and one_year is not None
        and quarterly_yoy >= 20
        and quarterly_yoy > one_year
    ):
        return "RAPIDLY_IMPROVING"

    if (
        one_year is not None
        and three_year is not None
        and one_year >= three_year + 5
        and one_year > 0
    ):
        return "IMPROVING"

    if (
        positive_count == len(recent_values)
        and recent_average >= 10
    ):
        return "HEALTHY_GROWTH"

    if (
        one_year is not None
        and three_year is not None
        and one_year < three_year - 5
    ):
        return "SLOWING"

    if negative_count > positive_count:
        return "DETERIORATING"

    if (
        five_year is not None
        and five_year < 0
        and one_year is not None
        and one_year > 0
    ):
        return "TURNING_POSITIVE"

    return "STABLE"


def _acceleration_state(
    revenue_1y: Optional[float],
    revenue_3y: Optional[float],
    revenue_q_yoy: Optional[float],
    pat_1y: Optional[float],
    pat_3y: Optional[float],
    pat_q_yoy: Optional[float],
    eps_1y: Optional[float],
    eps_3y: Optional[float],
    eps_q_yoy: Optional[float],
) -> str:
    """
    Detect broad business acceleration.

    Revenue, PAT and EPS are considered together so one
    isolated metric does not create a strong signal.
    """

    accelerating = 0
    deteriorating = 0
    evidence = 0

    groups = (
        (revenue_1y, revenue_3y, revenue_q_yoy),
        (pat_1y, pat_3y, pat_q_yoy),
        (eps_1y, eps_3y, eps_q_yoy),
    )

    for one_year, three_year, quarterly_yoy in groups:

        if one_year is not None and three_year is not None:
            evidence += 1

            if one_year >= three_year + 5:
                accelerating += 1
            elif one_year <= three_year - 5:
                deteriorating += 1

        if quarterly_yoy is not None and one_year is not None:
            evidence += 1

            if quarterly_yoy >= one_year + 5:
                accelerating += 1
            elif quarterly_yoy <= one_year - 10:
                deteriorating += 1

    if evidence == 0:
        return "UNKNOWN"

    if accelerating >= 4 and accelerating > deteriorating:
        return "STRONG_ACCELERATION"

    if accelerating >= 2 and accelerating > deteriorating:
        return "ACCELERATING"

    if deteriorating >= 3 and deteriorating > accelerating:
        return "DECELERATING"

    return "STABLE"


def build_growth_metrics(
    history: FundamentalHistory,
) -> GrowthMetrics:
    """
    Build multi-horizon business growth intelligence.

    Annual:
        1Y growth
        2Y CAGR
        3Y CAGR
        5Y CAGR

    Quarterly:
        latest QoQ
        latest same-quarter YoY

    Direction:
        Revenue
        PAT
        EPS

    Acceleration:
        Combined Revenue + PAT + EPS evidence
    """

    annual = history.annual
    quarterly = history.quarterly

    revenue_1y = _latest_growth(
        annual,
        "revenue",
    )

    revenue_2y = _historical_cagr(
        annual,
        "revenue",
        2,
    )

    revenue_3y = _historical_cagr(
        annual,
        "revenue",
        3,
    )

    revenue_5y = _historical_cagr(
        annual,
        "revenue",
        5,
    )

    pat_1y = _latest_growth(
        annual,
        "pat",
    )

    pat_2y = _historical_cagr(
        annual,
        "pat",
        2,
    )

    pat_3y = _historical_cagr(
        annual,
        "pat",
        3,
    )

    pat_5y = _historical_cagr(
        annual,
        "pat",
        5,
    )

    eps_1y = _latest_growth(
        annual,
        "eps",
    )

    eps_2y = _historical_cagr(
        annual,
        "eps",
        2,
    )

    eps_3y = _historical_cagr(
        annual,
        "eps",
        3,
    )

    eps_5y = _historical_cagr(
        annual,
        "eps",
        5,
    )

    revenue_qoq = _latest_growth(
        quarterly,
        "revenue",
    )

    pat_qoq = _latest_growth(
        quarterly,
        "pat",
    )

    eps_qoq = _latest_growth(
        quarterly,
        "eps",
    )

    revenue_yoy = _quarterly_yoy(
        quarterly,
        "revenue",
    )

    pat_yoy = _quarterly_yoy(
        quarterly,
        "pat",
    )

    eps_yoy = _quarterly_yoy(
        quarterly,
        "eps",
    )

    revenue_trend = _direction(
        revenue_1y,
        revenue_2y,
        revenue_3y,
        revenue_5y,
        revenue_yoy,
    )

    pat_trend = _direction(
        pat_1y,
        pat_2y,
        pat_3y,
        pat_5y,
        pat_yoy,
    )

    eps_trend = _direction(
        eps_1y,
        eps_2y,
        eps_3y,
        eps_5y,
        eps_yoy,
    )

    acceleration = _acceleration_state(
        revenue_1y,
        revenue_3y,
        revenue_yoy,
        pat_1y,
        pat_3y,
        pat_yoy,
        eps_1y,
        eps_3y,
        eps_yoy,
    )

    return GrowthMetrics(
        revenue_1y_growth=revenue_1y,
        revenue_2y_cagr=revenue_2y,
        revenue_3y_cagr=revenue_3y,
        revenue_5y_cagr=revenue_5y,

        pat_1y_growth=pat_1y,
        pat_2y_cagr=pat_2y,
        pat_3y_cagr=pat_3y,
        pat_5y_cagr=pat_5y,

        eps_1y_growth=eps_1y,
        eps_2y_cagr=eps_2y,
        eps_3y_cagr=eps_3y,
        eps_5y_cagr=eps_5y,

        quarterly_revenue_qoq=revenue_qoq,
        quarterly_pat_qoq=pat_qoq,
        quarterly_eps_qoq=eps_qoq,

        quarterly_revenue_yoy=revenue_yoy,
        quarterly_pat_yoy=pat_yoy,
        quarterly_eps_yoy=eps_yoy,

        revenue_trend=revenue_trend,
        pat_trend=pat_trend,
        eps_trend=eps_trend,

        acceleration=acceleration,
    )