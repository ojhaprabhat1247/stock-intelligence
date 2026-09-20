from __future__ import annotations

from datetime import datetime
from math import isfinite
from typing import Any

from app.discovery.models import (
    DiscoveryEvidence,
    EvidenceFamily,
    EvidenceStatus,
)


_POSITIVE = {
    "RAPIDLY_IMPROVING": 95.0,
    "TURNAROUND": 90.0,
    "IMPROVING": 82.0,
    "ACCELERATING": 88.0,
    "STRONG": 85.0,
    "GOOD": 75.0,
    "SUPPORTIVE": 75.0,
    "STABLE": 55.0,
    "MIXED": 50.0,
    "NEUTRAL": 50.0,
    "DETERIORATING": 20.0,
    "DECELERATING": 20.0,
    "WEAK": 30.0,
    "POOR": 20.0,
    "NEGATIVE": 15.0,
}


def _upper(value: Any) -> str:
    return str(value).strip().upper() if value is not None else "UNKNOWN"


def _bounded(value: Any, default: float = 50.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(0.0, min(100.0, number))


def unavailable(
    family: EvidenceFamily,
    reason: str,
    *,
    source: str | None = None,
) -> DiscoveryEvidence:
    return DiscoveryEvidence(
        family=family,
        status=EvidenceStatus.UNAVAILABLE,
        confidence=0.0,
        quality=0.0,
        source=source,
        reason=reason,
    )


def technical_evidence(
    technical: dict | None,
    *,
    observed_at: datetime | None = None,
    available_at: datetime | None = None,
) -> DiscoveryEvidence:
    if not isinstance(technical, dict):
        return unavailable(EvidenceFamily.TECHNICAL_EMERGENCE, "TECHNICAL_UNAVAILABLE")

    # Technical V2's legacy ``discovery`` payload mixes technical conditions
    # with market/sector relative strength.  It must never be used here because
    # Discovery V1 owns MARKET_RS and SECTOR_RS as separate evidence families.
    scorecard = technical.get("technical_score")
    if isinstance(scorecard, dict):
        technical = scorecard
    elif isinstance(technical.get("discovery"), dict):
        return unavailable(
            EvidenceFamily.TECHNICAL_EMERGENCE,
            "TECHNICAL_V2_DISCOVERY_COMPOSITE_NOT_PERMITTED",
            source="TECHNICAL_V2",
        )

    raw = technical.get("score")
    if raw is None:
        return unavailable(EvidenceFamily.TECHNICAL_EMERGENCE, "TECHNICAL_SCORE_UNAVAILABLE")

    return DiscoveryEvidence(
        family=EvidenceFamily.TECHNICAL_EMERGENCE,
        status=EvidenceStatus.AVAILABLE,
        score=_bounded(raw),
        confidence=_bounded(technical.get("confidence", 0.0), 0.0),
        quality=_bounded(technical.get("coverage", 0.0), 0.0),
        observed_at=observed_at,
        available_at=available_at,
        source="TECHNICAL_V2",
        details={
            "technical_score_source": "TECHNICAL_V2_TECHNICAL_SCORE",
            "rs_excluded": True,
        },
    )


def rs_evidence(
    result: dict | None,
    family: EvidenceFamily,
    *,
    observed_at: datetime | None = None,
    available_at: datetime | None = None,
) -> DiscoveryEvidence:
    if family not in {EvidenceFamily.MARKET_RS, EvidenceFamily.SECTOR_RS}:
        raise ValueError("RS evidence family must be MARKET_RS or SECTOR_RS.")
    if not isinstance(result, dict):
        return unavailable(family, "RS_UNAVAILABLE")

    periods = result.get("periods")
    if not isinstance(periods, dict):
        return unavailable(family, "RS_PERIODS_UNAVAILABLE")

    values = []
    for key in ("1M", "3M", "6M"):
        item = periods.get(key)
        if isinstance(item, dict) and item.get("relative_return") is not None:
            try:
                values.append(float(item["relative_return"]))
            except (TypeError, ValueError):
                pass

    if not values:
        return unavailable(family, "RS_VALUES_UNAVAILABLE")

    positive_fraction = sum(value > 0 for value in values) / len(values)
    level_score = 35.0 + positive_fraction * 45.0
    acceleration = _upper(result.get("acceleration"))
    accel_adjustment = {
        "IMPROVING": 15.0,
        "ACCELERATING": 15.0,
        "MIXED": 0.0,
        "WEAKENING": -15.0,
        "DECELERATING": -15.0,
    }.get(acceleration, 0.0)

    score = _bounded(level_score + accel_adjustment)
    coverage = len(values) / 3.0 * 100.0

    return DiscoveryEvidence(
        family=family,
        status=EvidenceStatus.AVAILABLE,
        score=score,
        confidence=coverage,
        quality=coverage,
        observed_at=observed_at,
        available_at=available_at,
        source="RELATIVE_STRENGTH",
        details={
            "acceleration": acceleration,
            "leadership": result.get("leadership"),
            "positive_periods": sum(value > 0 for value in values),
        },
    )


def business_evidence(
    fundamental: dict | None,
    *,
    observed_at: datetime | None = None,
    available_at: datetime | None = None,
) -> DiscoveryEvidence:
    if not isinstance(fundamental, dict) or _upper(fundamental.get("status")) != "AVAILABLE":
        return unavailable(EvidenceFamily.BUSINESS_TRAJECTORY, "FUNDAMENTALS_UNAVAILABLE")

    trajectory = _upper(fundamental.get("trajectory"))
    score = _POSITIVE.get(trajectory)
    if score is None:
        raw = fundamental.get("score")
        if raw is None:
            return unavailable(EvidenceFamily.BUSINESS_TRAJECTORY, "TRAJECTORY_UNAVAILABLE")
        score = _bounded(raw)

    if fundamental.get("turnaround"):
        score = max(score, 88.0)
    if fundamental.get("acceleration"):
        score = min(100.0, score + 7.0)

    profit = _upper(fundamental.get("profit_trend"))
    cashflow = _upper(fundamental.get("cashflow_trend"))
    if profit == "DETERIORATING":
        score -= 12.0
    if cashflow == "DETERIORATING":
        score -= 10.0

    return DiscoveryEvidence(
        family=EvidenceFamily.BUSINESS_TRAJECTORY,
        status=EvidenceStatus.AVAILABLE,
        score=_bounded(score),
        confidence=_bounded(fundamental.get("confidence", 0.0), 0.0),
        quality=_bounded(fundamental.get("confidence", 0.0), 0.0),
        observed_at=observed_at,
        available_at=available_at,
        source=fundamental.get("source") or "FUNDAMENTAL_ENGINE",
        details={
            "trajectory": trajectory,
            "revenue_trend": fundamental.get("revenue_trend"),
            "profit_trend": fundamental.get("profit_trend"),
            "cashflow_trend": fundamental.get("cashflow_trend"),
            "turnaround": bool(fundamental.get("turnaround")),
            "acceleration": bool(fundamental.get("acceleration")),
        },
    )


def _finite_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if isfinite(number) else None


def capital_evidence(
    analysis: Any,
    *,
    observed_at: datetime | None = None,
    available_at: datetime | None = None,
) -> DiscoveryEvidence:
    score_obj = getattr(analysis, "score", None)
    if score_obj is None:
        return unavailable(EvidenceFamily.CAPITAL_QUALITY, "CAPITAL_DATA_UNAVAILABLE")

    # FundamentalScore serializes unavailable components as 0.0. Availability
    # must therefore come from the actual inputs consumed by the corresponding
    # fundamental_engine component scorer, not from that serialized score.
    # Raw CFO/capex/net_debt and trend labels alone do not produce a score.
    components = (
        ("cashflow", "cashflow_score", 0.50,
         ("cfo_to_pat", "free_cash_flow", "cfo_1y_growth", "cfo_2y_cagr",
          "cfo_3y_cagr", "cfo_5y_cagr")),
        ("balance_sheet", "balance_sheet_score", 0.30,
         ("debt_to_equity", "interest_coverage")),
        ("profitability", "profitability_score", 0.20,
         ("roe", "roce", "ebitda_margin", "pat_margin")),
    )
    component_scores = {}
    values = []
    for component_name, score_name, weight, inputs in components:
        component = getattr(analysis, component_name, None)
        has_data = any(
            _finite_number(getattr(component, name, None)) is not None
            for name in inputs
        )
        value = _finite_number(getattr(score_obj, score_name, None)) if has_data else None
        if value is not None and not 0.0 <= value <= 100.0:
            value = None
        component_scores[score_name] = value
        if value is not None:
            values.append((value, weight))

    if not values:
        return unavailable(EvidenceFamily.CAPITAL_QUALITY, "CAPITAL_SCORE_UNAVAILABLE")

    # Do not renormalize missing evidence into false certainty.
    score = 50.0 + sum(weight * (value - 50.0) for value, weight in values)
    coverage = sum(weight for _, weight in values) * 100.0

    return DiscoveryEvidence(
        family=EvidenceFamily.CAPITAL_QUALITY,
        status=EvidenceStatus.AVAILABLE,
        score=_bounded(score),
        confidence=coverage,
        quality=coverage,
        observed_at=observed_at,
        available_at=available_at,
        source=getattr(analysis, "source", None) or "FUNDAMENTAL_ENGINE",
        details={**component_scores, "component_coverage": coverage},
    )


def catalyst_evidence(
    catalyst: dict | None,
    *,
    observed_at: datetime | None = None,
    available_at: datetime | None = None,
) -> DiscoveryEvidence:
    if (
        not isinstance(catalyst, dict)
        or catalyst.get("available") is not True
        or catalyst.get("score") is None
    ):
        return unavailable(EvidenceFamily.CATALYST_SUPPORT, "CATALYST_UNAVAILABLE")

    return DiscoveryEvidence(
        family=EvidenceFamily.CATALYST_SUPPORT,
        status=EvidenceStatus.AVAILABLE,
        score=_bounded(catalyst["score"]),
        confidence=_bounded(catalyst.get("confidence", 50.0), 50.0),
        quality=_bounded(catalyst.get("quality", catalyst.get("confidence", 50.0)), 50.0),
        observed_at=observed_at,
        available_at=available_at,
        source=catalyst.get("source") or "CATALYST",
        details={"state": catalyst.get("state")},
    )
