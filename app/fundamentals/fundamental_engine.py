from __future__ import annotations

from typing import Optional

from app.fundamentals.cashflow_engine import build_cashflow_metrics
from app.fundamentals.growth_engine import build_growth_metrics
from app.fundamentals.metrics import (
    debt_to_equity,
    interest_coverage,
    margin,
    net_debt,
)
from app.fundamentals.models import (
    BalanceSheetMetrics,
    CashFlowMetrics,
    FundamentalAnalysis,
    FundamentalHistory,
    FundamentalScore,
    FundamentalTrajectory,
    GrowthMetrics,
    ProfitabilityMetrics,
)


# ---------------------------------------------------------------------------
# Basic helpers
# ---------------------------------------------------------------------------

def _number(value) -> Optional[float]:
    if value is None:
        return None

    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _latest(history: FundamentalHistory):
    if not history.annual:
        return None

    return history.annual[-1]


def _previous(history: FundamentalHistory):
    if len(history.annual) < 2:
        return None

    return history.annual[-2]


def _direction(
    previous: Optional[float],
    latest: Optional[float],
    *,
    higher_is_better: bool = True,
    tolerance: float = 0.0,
) -> str:

    if previous is None or latest is None:
        return "UNKNOWN"

    change = latest - previous

    if abs(change) <= tolerance:
        return "STABLE"

    improving = change > 0

    if not higher_is_better:
        improving = not improving

    return "IMPROVING" if improving else "DETERIORATING"


# ---------------------------------------------------------------------------
# Profitability
# ---------------------------------------------------------------------------

def _build_profitability(
    history: FundamentalHistory,
) -> ProfitabilityMetrics:

    latest = _latest(history)

    if latest is None:
        return ProfitabilityMetrics()

    previous = _previous(history)

    latest_revenue = _number(latest.revenue)
    latest_ebitda = _number(latest.ebitda)
    latest_pat = _number(latest.pat)

    ebitda_margin = margin(
        latest_ebitda,
        latest_revenue,
    )

    pat_margin = margin(
        latest_pat,
        latest_revenue,
    )

    roe = _number(latest.roe)
    roce = _number(latest.roce)

    previous_ebitda_margin = None
    previous_pat_margin = None
    previous_roe = None
    previous_roce = None

    if previous is not None:
        previous_revenue = _number(previous.revenue)

        previous_ebitda_margin = margin(
            _number(previous.ebitda),
            previous_revenue,
        )

        previous_pat_margin = margin(
            _number(previous.pat),
            previous_revenue,
        )

        previous_roe = _number(previous.roe)
        previous_roce = _number(previous.roce)

    return ProfitabilityMetrics(
        ebitda_margin=ebitda_margin,
        pat_margin=pat_margin,
        roe=roe,
        roce=roce,

        ebitda_margin_trend=_direction(
            previous_ebitda_margin,
            ebitda_margin,
            tolerance=0.5,
        ),

        pat_margin_trend=_direction(
            previous_pat_margin,
            pat_margin,
            tolerance=0.5,
        ),

        roe_trend=_direction(
            previous_roe,
            roe,
            tolerance=0.5,
        ),

        roce_trend=_direction(
            previous_roce,
            roce,
            tolerance=0.5,
        ),
    )


# ---------------------------------------------------------------------------
# Balance sheet
# ---------------------------------------------------------------------------

def _build_balance_sheet(
    history: FundamentalHistory,
) -> BalanceSheetMetrics:

    latest = _latest(history)

    if latest is None:
        return BalanceSheetMetrics()

    previous = _previous(history)

    latest_debt = _number(latest.total_debt)
    latest_equity = _number(latest.total_equity)
    latest_cash = _number(latest.cash)

    latest_de = debt_to_equity(
        latest_debt,
        latest_equity,
    )

    latest_net_debt = net_debt(
        latest_debt,
        latest_cash,
    )

    latest_interest_coverage = interest_coverage(
        _number(latest.ebit),
        _number(latest.interest_expense),
    )

    previous_de = None

    if previous is not None:
        previous_de = debt_to_equity(
            _number(previous.total_debt),
            _number(previous.total_equity),
        )

    debt_trend = _direction(
        previous_de,
        latest_de,
        higher_is_better=False,
        tolerance=0.05,
    )

    if latest_de is None:
        balance_trend = "UNKNOWN"

    elif debt_trend == "IMPROVING":
        balance_trend = "IMPROVING"

    elif (
        latest_interest_coverage is not None
        and latest_interest_coverage < 1.5
    ):
        balance_trend = "WEAK"

    elif debt_trend == "DETERIORATING":
        balance_trend = "DETERIORATING"

    else:
        balance_trend = "STABLE"

    return BalanceSheetMetrics(
        debt_to_equity=latest_de,
        net_debt=latest_net_debt,
        interest_coverage=latest_interest_coverage,
        debt_trend=debt_trend,
        balance_sheet_trend=balance_trend,
    )


# ---------------------------------------------------------------------------
# Scoring helpers
# ---------------------------------------------------------------------------

def _growth_value_score(
    value: Optional[float],
) -> Optional[float]:

    if value is None:
        return None

    if value >= 30:
        return 100.0

    if value >= 20:
        return 90.0

    if value >= 12:
        return 80.0

    if value >= 7:
        return 70.0

    if value >= 3:
        return 60.0

    if value >= 0:
        return 50.0

    if value >= -10:
        return 30.0

    return 10.0


def _average_available(
    values: list[Optional[float]],
) -> Optional[float]:

    available = [
        value
        for value in values
        if value is not None
    ]

    if not available:
        return None

    return sum(available) / len(available)


def _growth_score(
    growth: GrowthMetrics,
) -> Optional[float]:
    """
    Recent growth receives meaningful importance.

    Long history remains useful, but an emerging company
    is not automatically suppressed because its 5Y history
    was weak.
    """

    recent = _average_available([
        _growth_value_score(growth.revenue_1y_growth),
        _growth_value_score(growth.pat_1y_growth),
        _growth_value_score(growth.eps_1y_growth),

        _growth_value_score(growth.quarterly_revenue_yoy),
        _growth_value_score(growth.quarterly_pat_yoy),
        _growth_value_score(growth.quarterly_eps_yoy),
    ])

    medium = _average_available([
        _growth_value_score(growth.revenue_2y_cagr),
        _growth_value_score(growth.revenue_3y_cagr),

        _growth_value_score(growth.pat_2y_cagr),
        _growth_value_score(growth.pat_3y_cagr),

        _growth_value_score(growth.eps_2y_cagr),
        _growth_value_score(growth.eps_3y_cagr),
    ])

    long_term = _average_available([
        _growth_value_score(growth.revenue_5y_cagr),
        _growth_value_score(growth.pat_5y_cagr),
        _growth_value_score(growth.eps_5y_cagr),
    ])

    components: list[tuple[float, float]] = []

    if recent is not None:
        components.append((recent, 0.50))

    if medium is not None:
        components.append((medium, 0.35))

    if long_term is not None:
        components.append((long_term, 0.15))

    if not components:
        return None

    total_weight = sum(weight for _, weight in components)

    return sum(
        score * weight
        for score, weight in components
    ) / total_weight


def _profitability_score(
    profitability: ProfitabilityMetrics,
) -> Optional[float]:
    """
    ROE/ROCE are useful quality evidence but are not
    hard rejection rules for emerging/turnaround stocks.
    """

    scores: list[float] = []

    if profitability.roe is not None:
        if profitability.roe >= 20:
            scores.append(95)
        elif profitability.roe >= 15:
            scores.append(85)
        elif profitability.roe >= 10:
            scores.append(70)
        elif profitability.roe >= 5:
            scores.append(55)
        elif profitability.roe >= 0:
            scores.append(40)
        else:
            scores.append(20)

    if profitability.roce is not None:
        if profitability.roce >= 20:
            scores.append(95)
        elif profitability.roce >= 15:
            scores.append(85)
        elif profitability.roce >= 10:
            scores.append(70)
        elif profitability.roce >= 5:
            scores.append(55)
        elif profitability.roce >= 0:
            scores.append(40)
        else:
            scores.append(20)

    for value in (
        profitability.ebitda_margin,
        profitability.pat_margin,
    ):
        if value is not None:
            if value >= 20:
                scores.append(90)
            elif value >= 12:
                scores.append(80)
            elif value >= 7:
                scores.append(70)
            elif value >= 3:
                scores.append(55)
            elif value >= 0:
                scores.append(40)
            else:
                scores.append(15)

    return (
        sum(scores) / len(scores)
        if scores
        else None
    )


def _balance_sheet_score(
    balance: BalanceSheetMetrics,
) -> Optional[float]:

    scores: list[float] = []

    de = balance.debt_to_equity

    if de is not None:
        if de <= 0.25:
            scores.append(95)
        elif de <= 0.5:
            scores.append(85)
        elif de <= 1.0:
            scores.append(70)
        elif de <= 1.5:
            scores.append(55)
        elif de <= 2.5:
            scores.append(40)
        else:
            scores.append(20)

    coverage = balance.interest_coverage

    if coverage is not None:
        if coverage >= 8:
            scores.append(95)
        elif coverage >= 5:
            scores.append(85)
        elif coverage >= 3:
            scores.append(70)
        elif coverage >= 1.5:
            scores.append(50)
        elif coverage >= 1:
            scores.append(30)
        else:
            scores.append(10)

    if not scores:
        return None

    score = sum(scores) / len(scores)

    # Improving leverage should receive recognition,
    # especially during a business turnaround.
    if balance.debt_trend == "IMPROVING":
        score += 7

    elif balance.debt_trend == "DETERIORATING":
        score -= 7

    return max(0.0, min(100.0, score))


def _cashflow_score(
    cashflow: CashFlowMetrics,
) -> Optional[float]:

    scores: list[float] = []

    conversion = cashflow.cfo_to_pat

    if conversion is not None:
        if conversion >= 1.2:
            scores.append(100)
        elif conversion >= 1.0:
            scores.append(90)
        elif conversion >= 0.8:
            scores.append(75)
        elif conversion >= 0.5:
            scores.append(55)
        elif conversion >= 0:
            scores.append(30)
        else:
            scores.append(10)

    if cashflow.free_cash_flow is not None:
        scores.append(
            80
            if cashflow.free_cash_flow > 0
            else 25
        )

    cfo_growth_score = _average_available([
        _growth_value_score(cashflow.cfo_1y_growth),
        _growth_value_score(cashflow.cfo_2y_cagr),
        _growth_value_score(cashflow.cfo_3y_cagr),
        _growth_value_score(cashflow.cfo_5y_cagr),
    ])

    if cfo_growth_score is not None:
        scores.append(cfo_growth_score)

    if not scores:
        return None

    score = sum(scores) / len(scores)

    if cashflow.cfo_trend in (
        "IMPROVING",
        "TURNING_POSITIVE",
    ):
        score += 8

    if cashflow.fcf_trend in (
        "IMPROVING",
        "TURNING_POSITIVE",
    ):
        score += 6

    if cashflow.cfo_trend == "DETERIORATING":
        score -= 10

    if cashflow.profit_quality == "WEAK":
        score -= 12

    return max(0.0, min(100.0, score))


# ---------------------------------------------------------------------------
# Fundamental trajectory
# ---------------------------------------------------------------------------

def _build_trajectory(
    growth: GrowthMetrics,
    profitability: ProfitabilityMetrics,
    balance: BalanceSheetMetrics,
    cashflow: CashFlowMetrics,
) -> FundamentalTrajectory:

    positive: list[str] = []
    negative: list[str] = []

    strong_growth_states = {
        "RAPIDLY_IMPROVING",
        "IMPROVING",
        "HEALTHY_GROWTH",
        "TURNING_POSITIVE",
    }

    weak_growth_states = {
        "DETERIORATING",
        "SLOWING",
    }

    for name, state in (
        ("Revenue", growth.revenue_trend),
        ("Profit", growth.pat_trend),
        ("EPS", growth.eps_trend),
    ):
        if state in strong_growth_states:
            positive.append(f"{name} trend is {state}")

        elif state in weak_growth_states:
            negative.append(f"{name} trend is {state}")

    margin_states = (
        profitability.ebitda_margin_trend,
        profitability.pat_margin_trend,
    )

    margin_positive = sum(
        state == "IMPROVING"
        for state in margin_states
    )

    margin_negative = sum(
        state == "DETERIORATING"
        for state in margin_states
    )

    if margin_positive > margin_negative:
        margin_direction = "IMPROVING"
        positive.append("Profit margins are improving")

    elif margin_negative > margin_positive:
        margin_direction = "DETERIORATING"
        negative.append("Profit margins are deteriorating")

    elif any(state != "UNKNOWN" for state in margin_states):
        margin_direction = "STABLE"

    else:
        margin_direction = "UNKNOWN"

    if cashflow.cfo_trend in (
        "IMPROVING",
        "TURNING_POSITIVE",
    ):
        positive.append(
            f"Operating cash flow is {cashflow.cfo_trend}"
        )

    elif cashflow.cfo_trend == "DETERIORATING":
        negative.append(
            "Operating cash flow is deteriorating"
        )

    if balance.debt_trend == "IMPROVING":
        positive.append("Debt trajectory is improving")

    elif balance.debt_trend == "DETERIORATING":
        negative.append("Debt trajectory is deteriorating")

    acceleration_detected = growth.acceleration in {
        "ACCELERATING",
        "STRONG_ACCELERATION",
    }

    if acceleration_detected:
        positive.append(
            f"Business growth is {growth.acceleration}"
        )

    elif growth.acceleration == "DECELERATING":
        negative.append("Business growth is decelerating")

    turnaround_signals = 0

    if growth.revenue_trend == "TURNING_POSITIVE":
        turnaround_signals += 1

    if growth.pat_trend == "TURNING_POSITIVE":
        turnaround_signals += 1

    if growth.eps_trend == "TURNING_POSITIVE":
        turnaround_signals += 1

    if cashflow.cfo_trend == "TURNING_POSITIVE":
        turnaround_signals += 1

    if cashflow.fcf_trend == "TURNING_POSITIVE":
        turnaround_signals += 1

    turnaround_detected = turnaround_signals >= 2

    if turnaround_detected:
        overall = "TURNAROUND"

    elif (
        acceleration_detected
        and len(positive) >= 4
        and len(positive) > len(negative)
    ):
        overall = "RAPIDLY_IMPROVING"

    elif len(positive) >= 3 and len(positive) > len(negative):
        overall = "IMPROVING"

    elif len(negative) >= 3 and len(negative) > len(positive):
        overall = "DETERIORATING"

    elif positive or negative:
        overall = "STABLE"

    else:
        overall = "UNKNOWN"

    return FundamentalTrajectory(
        overall=overall,

        revenue=growth.revenue_trend,
        profit=growth.pat_trend,
        eps=growth.eps_trend,
        margins=margin_direction,
        cashflow=cashflow.cfo_trend,
        balance_sheet=balance.balance_sheet_trend,

        turnaround_detected=turnaround_detected,
        acceleration_detected=acceleration_detected,

        positive_signals=tuple(positive),
        negative_signals=tuple(negative),
    )


def _trajectory_score(
    trajectory: FundamentalTrajectory,
) -> Optional[float]:

    mapping = {
        "RAPIDLY_IMPROVING": 100.0,
        "TURNAROUND": 90.0,
        "IMPROVING": 85.0,
        "STABLE": 60.0,
        "DETERIORATING": 25.0,
    }

    return mapping.get(
        trajectory.overall
    )


# ---------------------------------------------------------------------------
# Final fundamental score
# ---------------------------------------------------------------------------

def _classification(
    score: float,
) -> str:

    if score >= 82:
        return "STRONG"

    if score >= 68:
        return "GOOD"

    if score >= 52:
        return "MIXED"

    return "WEAK"


def _build_score(
    growth: GrowthMetrics,
    profitability: ProfitabilityMetrics,
    balance: BalanceSheetMetrics,
    cashflow: CashFlowMetrics,
    trajectory: FundamentalTrajectory,
) -> FundamentalScore:

    growth_score = _growth_score(growth)
    profitability_score = _profitability_score(
        profitability
    )
    balance_score = _balance_sheet_score(balance)
    cashflow_score = _cashflow_score(cashflow)
    trajectory_score = _trajectory_score(trajectory)

    # Growth + trajectory + cash flow deliberately receive
    # the largest share for emerging-leader discovery.
    #
    # These are starting research weights, NOT permanently
    # frozen production weights. Historical winner/loser,
    # OOS and walk-forward testing will calibrate them.
    components = (
        (growth_score, 0.30),
        (trajectory_score, 0.25),
        (cashflow_score, 0.20),
        (profitability_score, 0.15),
        (balance_score, 0.10),
    )

    available = [
        (score, weight)
        for score, weight in components
        if score is not None
    ]

    if not available:
        return FundamentalScore()

    total_weight = sum(
        weight
        for _, weight in available
    )

    total = sum(
        score * weight
        for score, weight in available
    ) / total_weight

    # Confidence reflects availability of the major
    # independent fundamental components.
    confidence = (
        len(available)
        / len(components)
        * 100.0
    )

    if confidence < 40:
        classification = "INSUFFICIENT_DATA"
    else:
        classification = _classification(total)

    return FundamentalScore(
        total_score=round(total, 2),

        growth_score=round(growth_score or 0.0, 2),

        profitability_score=round(
            profitability_score or 0.0,
            2,
        ),

        balance_sheet_score=round(
            balance_score or 0.0,
            2,
        ),

        cashflow_score=round(
            cashflow_score or 0.0,
            2,
        ),

        trajectory_score=round(
            trajectory_score or 0.0,
            2,
        ),

        classification=classification,
        confidence=round(confidence, 2),
    )


# ---------------------------------------------------------------------------
# Public engine
# ---------------------------------------------------------------------------

def analyze_fundamentals(
    history: FundamentalHistory,
) -> FundamentalAnalysis:

    if not isinstance(history, FundamentalHistory):
        raise TypeError(
            "history must be FundamentalHistory"
        )

    growth = build_growth_metrics(history)

    profitability = _build_profitability(
        history
    )

    balance = _build_balance_sheet(
        history
    )

    cashflow = build_cashflow_metrics(
        history
    )

    trajectory = _build_trajectory(
        growth=growth,
        profitability=profitability,
        balance=balance,
        cashflow=cashflow,
    )

    score = _build_score(
        growth=growth,
        profitability=profitability,
        balance=balance,
        cashflow=cashflow,
        trajectory=trajectory,
    )

    warnings = list(cashflow.warnings)

    if balance.balance_sheet_trend == "WEAK":
        warnings.append(
            "Balance-sheet risk requires closer review"
        )

    if trajectory.overall == "DETERIORATING":
        warnings.append(
            "Overall fundamental trajectory is deteriorating"
        )

    return FundamentalAnalysis(
        symbol=history.symbol,

        growth=growth,
        profitability=profitability,
        balance_sheet=balance,
        cashflow=cashflow,
        trajectory=trajectory,
        score=score,

        fundamental_view=score.classification,

        warnings=tuple(dict.fromkeys(warnings)),

        source=history.source,
        source_timestamp=history.source_timestamp,
    )