from __future__ import annotations
from math import fsum, isfinite

from dataclasses import dataclass, field
from typing import Any, Mapping


# ============================================================
# Public Decision States
# ============================================================

BUY_READY = "BUY_READY"
WAIT_FOR_PULLBACK = "WAIT_FOR_PULLBACK"
WAIT_FOR_BREAKOUT = "WAIT_FOR_BREAKOUT"
WATCH = "WATCH"
HOLD = "HOLD"
AVOID = "AVOID"
EXIT = "EXIT"
NO_VALID_SETUP = "NO_VALID_SETUP"
BLOCK = "BLOCK"


# ============================================================
# Prediction Horizons
# ============================================================

SHORT_TERM = "SHORT_TERM"      # 1-4 weeks
MEDIUM_TERM = "MEDIUM_TERM"    # 1-3 months
LONG_TERM = "LONG_TERM"        # 6-12 months


DECISION_MODEL_VERSION = "decision-v2.0"
DECISION_POLICY_VERSION = "policy-v2.1-fixed-weights"


# ============================================================
# Helpers
# ============================================================

def _upper(value: Any) -> str:
    if value is None:
        return "UNKNOWN"

    value = str(value).strip().upper()

    return value if value else "UNKNOWN"


def _number(
    value: Any,
    default: float | None = None,
) -> float | None:

    if value is None:
        return default

    try:
        return float(value)

    except (TypeError, ValueError):
        return default


def _clamp(
    value: float,
    low: float = 0.0,
    high: float = 100.0,
) -> float:

    return max(
        low,
        min(
            high,
            float(value),
        ),
    )


def _safe_tuple(
    value: Any,
) -> tuple:

    if value is None:
        return ()

    if isinstance(value, tuple):
        return value

    if isinstance(value, list):
        return tuple(value)

    return (value,)


# ============================================================
# Core Evidence Model
# ============================================================

@dataclass(frozen=True)
class DecisionChannel:
    name: str

    score: float | None

    state: str

    confidence: float

    available: bool

    veto: bool = False

    reasons: tuple[str, ...] = ()

    metadata: Mapping[str, Any] = field(
        default_factory=dict
    )

    horizon_evidence: Mapping[str, Any] | None = None

    def as_dict(self) -> dict:

        return {
            "name": self.name,

            "score": (
                round(
                    self.score,
                    2,
                )
                if self.score is not None
                else None
            ),

            "state": self.state,

            "confidence": round(
                self.confidence,
                2,
            ),

            "available": self.available,

            "veto": self.veto,

            "reasons": self.reasons,

            "metadata": dict(
                self.metadata
            ),
            **({"horizons": dict(self.horizon_evidence)} if self.horizon_evidence is not None else {}),
        }


# ============================================================
# Independent Prediction Model
# ============================================================

@dataclass(frozen=True)
class IndependentPrediction:
    source: str

    outlook: str

    score: float | None

    confidence: float

    available: bool

    reasons: tuple[str, ...] = ()

    metadata: Mapping[str, Any] = field(
        default_factory=dict
    )

    def as_dict(self) -> dict:

        return {
            "source": self.source,

            "outlook": self.outlook,

            "score": (
                round(
                    self.score,
                    2,
                )
                if self.score is not None
                else None
            ),

            "confidence": round(
                self.confidence,
                2,
            ),

            "available": self.available,

            "reasons": self.reasons,

            "metadata": dict(
                self.metadata
            ),
        }


# ============================================================
# Horizon Forecast Model
# ============================================================

@dataclass(frozen=True)
class HorizonForecast:
    horizon: str

    score: float | None

    outlook: str

    confidence: float

    evidence_coverage: float

    bull_probability: float | None

    base_probability: float | None

    bear_probability: float | None

    contributions: Mapping[str, float] = field(
        default_factory=dict
    )

    reasons: tuple[str, ...] = ()

    channel_audit: Mapping[str, Any] = field(default_factory=dict)
    observed_evidence_confidence: float = 0.0

    def as_dict(self) -> dict:

        return {
            "horizon": self.horizon,
            "scoring_policy": "FIXED_WEIGHT_DIRECTIONAL_ANCHOR_50",
            "channel_audit": dict(self.channel_audit),
            "observed_evidence_confidence": self.observed_evidence_confidence,

            "score": (
                round(
                    self.score,
                    2,
                )
                if self.score is not None
                else None
            ),

            "outlook": self.outlook,

            "confidence": round(
                self.confidence,
                2,
            ),

            "evidence_coverage": round(
                self.evidence_coverage,
                2,
            ),

            "bull_probability": (
                round(
                    self.bull_probability,
                    2,
                )
                if self.bull_probability
                is not None
                else None
            ),

            "base_probability": (
                round(
                    self.base_probability,
                    2,
                )
                if self.base_probability
                is not None
                else None
            ),

            "bear_probability": (
                round(
                    self.bear_probability,
                    2,
                )
                if self.bear_probability
                is not None
                else None
            ),

            "contributions": dict(
                self.contributions
            ),

            "reasons": self.reasons,
        }


# ============================================================
# Technical Intelligence
# ============================================================

def _technical_channel(
    record: dict,
) -> DecisionChannel:

    if record.get("technical_v2"):
        result = record["technical_v2"]
        scores = result["technical_score"]
        return DecisionChannel(name="TECHNICAL", score=scores["score"],
            state=result["technical"]["bias"], confidence=scores["confidence"],
            available=scores["coverage"]>0,
            reasons=("Bounded V2 evidence; RS, Leadership and risk excluded from technical votes",),
            metadata={"version":result["engine_version"],"coverage":scores["coverage"]})

    technical = (
        record.get("technical")
        or {}
    )

    bias = _upper(
        technical.get(
            "bias",
            record.get(
                "technical_bias"
            ),
        )
    )

    quality = _upper(
        technical.get(
            "quality",
            record.get(
                "technical_quality"
            ),
        )
    )

    quality_score = {
        "STRONG": 85.0,
        "MODERATE": 68.0,
        "WEAK": 40.0,
    }.get(
        quality,
        50.0,
    )

    bias_adjustment = {
        "BULLISH": 10.0,
        "NEUTRAL": 0.0,
        "BEARISH": -25.0,
    }.get(
        bias,
        0.0,
    )

    score = _clamp(
        quality_score
        + bias_adjustment
    )
    if bias == "BEARISH":
        score = {"STRONG": 5.0, "MODERATE": 22.0, "WEAK": 40.0}.get(quality, 50.0)
    elif bias == "NEUTRAL":
        score = 50.0

    trend = _upper(
        technical.get(
            "trend"
        )
    )

    macd = _upper(
        technical.get(
            "macd_direction"
        )
    )

    reasons = [
        f"Technical bias is {bias}",
        f"Technical quality is {quality}",
    ]

    if trend != "UNKNOWN":
        reasons.append(
            f"Trend is {trend}"
        )

    if macd != "UNKNOWN":
        reasons.append(
            f"MACD is {macd}"
        )

    return DecisionChannel(
        name="TECHNICAL",

        score=score,

        state=bias,

        confidence=(
            100.0
            if technical
            else 0.0
        ),

        available=bool(
            technical
            or bias != "UNKNOWN"
        ),

        reasons=tuple(
            reasons
        ),

        metadata={
            "bias": bias,
            "quality": quality,
            "trend": trend,
            "rsi": technical.get(
                "rsi"
            ),
            "macd_direction": macd,
        },
    )


def _technical_prediction(
    channel: DecisionChannel,
) -> IndependentPrediction:

    if not channel.available:

        return IndependentPrediction(
            source="TECHNICAL",
            outlook="UNAVAILABLE",
            score=None,
            confidence=0.0,
            available=False,
            reasons=(
                "Technical evidence unavailable",
            ),
        )

    if channel.state == "BULLISH":

        if (
            channel.score is not None
            and channel.score >= 80
        ):
            outlook = "STRONGLY_BULLISH"

        else:
            outlook = "BULLISH"

    elif channel.state == "BEARISH":

        if (
            channel.score is not None
            and channel.score <= 35
        ):
            outlook = "STRONGLY_BEARISH"

        else:
            outlook = "BEARISH"

    else:
        outlook = "NEUTRAL"

    return IndependentPrediction(
        source="TECHNICAL",

        outlook=outlook,

        score=channel.score,

        confidence=channel.confidence,

        available=True,

        reasons=channel.reasons,

        metadata=channel.metadata,
    )


# ============================================================
# Relative Strength Intelligence
# ============================================================

def _relative_strength_channel(
    name: str,
    state: dict | None,
) -> DecisionChannel:

    state = state or {}

    periods = (
        state.get("periods")
        or {}
    )

    relative_returns: list[float] = []

    positive = 0
    negative = 0

    for period_data in periods.values():

        if not isinstance(
            period_data,
            dict,
        ):
            continue

        relative_return = _number(
            period_data.get(
                "relative_return"
            )
        )

        period_state = _upper(
            period_data.get(
                "state"
            )
        )

        if relative_return is not None:

            relative_returns.append(
                relative_return
            )

        if period_state == "OUTPERFORMING":

            positive += 1

        elif period_state == "UNDERPERFORMING":

            negative += 1

    if not relative_returns:

        return DecisionChannel(
            name=name,

            score=None,

            state="UNAVAILABLE",

            confidence=0.0,

            available=False,

            reasons=(
                f"{name} evidence unavailable",
            ),
        )

    average_relative_return = (
        sum(relative_returns)
        / len(relative_returns)
    )

    score = 50.0

    score += positive * 11.0

    score -= negative * 11.0

    score += max(
        -15.0,
        min(
            15.0,
            average_relative_return,
        ),
    )

    acceleration = _upper(
        state.get(
            "acceleration"
        )
    )

    if acceleration in {
        "IMPROVING",
        "ACCELERATING",
        "STRONG_ACCELERATION",
    }:
        score += 8.0

    elif acceleration in {
        "DETERIORATING",
        "DECELERATING",
        "WEAKENING",
    }:
        score -= 8.0

    score = _clamp(
        score
    )

    if score >= 75:
        classification = "STRONG"

    elif score >= 60:
        classification = "POSITIVE"

    elif score >= 45:
        classification = "MIXED"

    else:
        classification = "WEAK"

    confidence = _clamp(
        len(relative_returns)
        / 3.0
        * 100.0
    )

    return DecisionChannel(
        name=name,

        score=score,

        state=classification,

        confidence=confidence,

        available=True,

        reasons=(
            f"{positive} outperforming periods",
            f"{negative} underperforming periods",
            (
                "Average relative return "
                f"{average_relative_return:.2f}%"
            ),
            (
                "Relative-strength acceleration "
                f"is {acceleration}"
            ),
        ),

        metadata={
            "positive_periods": positive,
            "negative_periods": negative,
            "average_relative_return": round(
                average_relative_return,
                2,
            ),
            "acceleration": acceleration,
        },
    )


def _relative_strength_prediction(
    source: str,
    channel: DecisionChannel,
) -> IndependentPrediction:

    if not channel.available:

        return IndependentPrediction(
            source=source,

            outlook="UNAVAILABLE",

            score=None,

            confidence=0.0,

            available=False,

            reasons=channel.reasons,
        )

    score = (
        channel.score
        if channel.score is not None
        else 50.0
    )

    if score >= 75:
        outlook = "STRONG_OUTPERFORMANCE"

    elif score >= 60:
        outlook = "OUTPERFORMING"

    elif score >= 45:
        outlook = "NEUTRAL"

    elif score >= 30:
        outlook = "UNDERPERFORMING"

    else:
        outlook = "STRONG_UNDERPERFORMANCE"

    return IndependentPrediction(
        source=source,

        outlook=outlook,

        score=channel.score,

        confidence=channel.confidence,

        available=True,

        reasons=channel.reasons,

        metadata=channel.metadata,
    )


# ============================================================
# Leadership Intelligence
# ============================================================

def _leadership_channel(
    record: dict,
) -> DecisionChannel:

    if record.get("technical_v2"):
        return DecisionChannel(name="LEADERSHIP", score=None, state="UNAVAILABLE",
            confidence=0.0, available=False,
            reasons=("V2 Leadership is derived discovery evidence; RS owns directional votes",))

    leader = (
        record.get("leader")
        or {}
    )

    score = _number(
        leader.get(
            "score",
            record.get(
                "leader_score"
            ),
        )
    )

    classification = _upper(
        leader.get(
            "classification",
            record.get(
                "leader_classification"
            ),
        )
    )

    if score is None:

        return DecisionChannel(
            name="LEADERSHIP",

            score=None,

            state="UNAVAILABLE",

            confidence=0.0,

            available=False,

            reasons=(
                "Leadership evidence unavailable",
            ),
        )

    return DecisionChannel(
        name="LEADERSHIP",

        score=_clamp(
            score
        ),

        state=classification,

        confidence=100.0,

        available=True,

        reasons=(
            (
                "Leadership classification "
                f"is {classification}"
            ),
        ),

        metadata={
            "classification": classification,

            "acceleration": leader.get(
                "acceleration"
            ),

            "high_proximity": leader.get(
                "high_proximity"
            ),
        },
    )


def _leadership_prediction(
    channel: DecisionChannel,
) -> IndependentPrediction:

    if not channel.available:

        return IndependentPrediction(
            source="LEADERSHIP",

            outlook="UNAVAILABLE",

            score=None,

            confidence=0.0,

            available=False,

            reasons=channel.reasons,
        )

    score = (
        channel.score
        if channel.score is not None
        else 50.0
    )

    if score >= 80:
        outlook = "STRONG_LEADER"

    elif score >= 65:
        outlook = "EMERGING_LEADER"

    elif score >= 45:
        outlook = "NEUTRAL"

    else:
        outlook = "LAGGARD"

    return IndependentPrediction(
        source="LEADERSHIP",

        outlook=outlook,

        score=channel.score,

        confidence=channel.confidence,

        available=True,

        reasons=channel.reasons,

        metadata=channel.metadata,
    )


# ============================================================
# Fundamental Intelligence
# ============================================================

def _fundamental_channels(
    record: dict,
) -> tuple[
    DecisionChannel,
    DecisionChannel,
    DecisionChannel,
]:

    fundamental = (
        record.get("fundamental")
        or {}
    )

    status = _upper(
        fundamental.get(
            "status"
        )
    )

    if status != "AVAILABLE":

        unavailable = (
            "Fundamental evidence unavailable"
        )

        return (
            DecisionChannel(
                name="FUNDAMENTAL_QUALITY",
                score=None,
                state="UNAVAILABLE",
                confidence=0.0,
                available=False,
                reasons=(unavailable,),
            ),

            DecisionChannel(
                name="FUNDAMENTAL_TRAJECTORY",
                score=None,
                state="UNAVAILABLE",
                confidence=0.0,
                available=False,
                reasons=(unavailable,),
            ),

            DecisionChannel(
                name="CASH_FLOW",
                score=None,
                state="UNAVAILABLE",
                confidence=0.0,
                available=False,
                reasons=(
                    "Cash-flow evidence unavailable",
                ),
            ),
        )

    confidence = _clamp(
        _number(
            fundamental.get(
                "confidence"
            ),
            0.0,
        )
        or 0.0
    )

    overall_score = _number(
        fundamental.get(
            "score"
        )
    )

    classification = _upper(
        fundamental.get(
            "classification"
        )
    )

    trajectory = _upper(
        fundamental.get(
            "trajectory"
        )
    )

    revenue_trend = _upper(
        fundamental.get(
            "revenue_trend"
        )
    )

    profit_trend = _upper(
        fundamental.get(
            "profit_trend"
        )
    )

    cashflow_quality = _upper(
        fundamental.get(
            "cashflow_quality"
        )
    )

    cashflow_trend = _upper(
        fundamental.get(
            "cashflow_trend"
        )
    )

    warnings = tuple(
        str(item)
        for item in (
            fundamental.get(
                "warnings"
            )
            or ()
        )
    )

    quality_channel = DecisionChannel(
        name="FUNDAMENTAL_QUALITY",

        score=(
            _clamp(
                overall_score
            )
            if overall_score is not None
            else None
        ),

        state=classification,

        confidence=confidence,

        available=True,

        reasons=(
            (
                "Fundamental classification "
                f"is {classification}"
            ),
            *warnings,
        ),

        metadata={
            "source": fundamental.get(
                "source"
            ),

            "source_timestamp": (
                fundamental.get(
                    "source_timestamp"
                )
            ),

            "support_state": (
                fundamental.get(
                    "support_state"
                )
            ),
        },
    )

    trajectory_score = {
        "RAPIDLY_IMPROVING": 95.0,
        "TURNAROUND": 90.0,
        "IMPROVING": 82.0,
        "STABLE": 60.0,
        "DETERIORATING": 25.0,
        "UNKNOWN": 50.0,
    }.get(
        trajectory,
        50.0,
    )

    trajectory_channel = DecisionChannel(
        name="FUNDAMENTAL_TRAJECTORY",

        score=trajectory_score,

        state=trajectory,

        confidence=confidence,

        available=True,

        reasons=(
            (
                "Fundamental trajectory "
                f"is {trajectory}"
            ),
            (
                "Revenue trend "
                f"is {revenue_trend}"
            ),
            (
                "Profit trend "
                f"is {profit_trend}"
            ),
        ),

        metadata={
            "revenue_trend": revenue_trend,

            "profit_trend": profit_trend,

            "turnaround": bool(
                fundamental.get(
                    "turnaround"
                )
            ),

            "acceleration": bool(
                fundamental.get(
                    "acceleration"
                )
            ),
        },
    )

    cashflow_score = {
        "STRONG": 90.0,
        "GOOD": 80.0,
        "HEALTHY": 80.0,
        "NORMAL": 65.0,
        "MIXED": 50.0,
        "WEAK": 30.0,
        "POOR": 20.0,
        "NEGATIVE": 15.0,
        "UNKNOWN": 50.0,
    }.get(
        cashflow_quality,
        50.0,
    )

    if cashflow_trend in {
        "IMPROVING",
        "TURNING_POSITIVE",
    }:
        cashflow_score += 8.0

    elif cashflow_trend == "DETERIORATING":
        cashflow_score -= 10.0

    cashflow_channel = DecisionChannel(
        name="CASH_FLOW",

        score=_clamp(
            cashflow_score
        ),

        state=cashflow_quality,

        confidence=confidence,

        available=True,

        reasons=(
            (
                "Cash-flow quality "
                f"is {cashflow_quality}"
            ),
            (
                "Cash-flow trend "
                f"is {cashflow_trend}"
            ),
        ),

        metadata={
            "trend": cashflow_trend,
            "warnings": warnings,
        },
    )

    return (
        quality_channel,
        trajectory_channel,
        cashflow_channel,
    )


def _fundamental_prediction(
    quality: DecisionChannel,
    trajectory: DecisionChannel,
) -> IndependentPrediction:

    if not quality.available:

        return IndependentPrediction(
            source="FUNDAMENTAL",

            outlook="UNAVAILABLE",

            score=None,

            confidence=0.0,

            available=False,

            reasons=(
                "Fundamental evidence unavailable",
            ),
        )

    quality_score = (
        quality.score
        if quality.score is not None
        else 50.0
    )

    trajectory_score = (
        trajectory.score
        if trajectory.score is not None
        else 50.0
    )

    # This is an independent fundamental view only.
    # It is NOT the final stock prediction.
    score = _clamp(
        quality_score * 0.55
        + trajectory_score * 0.45
    )

    if (
        trajectory.state
        in {
            "RAPIDLY_IMPROVING",
            "TURNAROUND",
        }
        and score >= 70
    ):
        outlook = "STRONGLY_IMPROVING"

    elif score >= 70:
        outlook = "POSITIVE"

    elif score >= 50:
        outlook = "STABLE"

    elif trajectory.state == "DETERIORATING":
        outlook = "DETERIORATING"

    else:
        outlook = "WEAK"

    return IndependentPrediction(
        source="FUNDAMENTAL",

        outlook=outlook,

        score=score,

        confidence=min(
            quality.confidence,
            trajectory.confidence,
        ),

        available=True,

        reasons=tuple(
            dict.fromkeys(
                quality.reasons
                + trajectory.reasons
            )
        ),

        metadata={
            "quality_state": (
                quality.state
            ),

            "trajectory_state": (
                trajectory.state
            ),
        },
    )


def _cashflow_prediction(
    channel: DecisionChannel,
) -> IndependentPrediction:

    if not channel.available:

        return IndependentPrediction(
            source="CASH_FLOW",

            outlook="UNAVAILABLE",

            score=None,

            confidence=0.0,

            available=False,

            reasons=channel.reasons,
        )

    score = (
        channel.score
        if channel.score is not None
        else 50.0
    )

    trend = _upper(
        channel.metadata.get(
            "trend"
        )
    )

    if (
        score >= 75
        and trend in {
            "IMPROVING",
            "TURNING_POSITIVE",
        }
    ):
        outlook = "STRONG_AND_IMPROVING"

    elif score >= 70:
        outlook = "HEALTHY"

    elif score >= 50:
        outlook = "MIXED"

    elif trend == "DETERIORATING":
        outlook = "DETERIORATING"

    else:
        outlook = "WEAK"

    return IndependentPrediction(
        source="CASH_FLOW",

        outlook=outlook,

        score=channel.score,

        confidence=channel.confidence,

        available=True,

        reasons=channel.reasons,

        metadata=channel.metadata,
    )


# ============================================================
# Optional Evidence: News / Catalyst / Valuation
# ============================================================

def _news_horizon_evidence(evidence):
    if (not isinstance(evidence, dict) or evidence.get("available") is not True
            or any(isinstance(evidence.get(k), bool)
                   or not isinstance(evidence.get(k), (int, float))
                   or not 0 <= evidence[k] <= 100 or not isfinite(evidence[k])
                   for k in ("score", "confidence"))):
        return {"available": False, "score": None, "confidence": 0.0,
                "state": "UNAVAILABLE"}
    return {"available": True, "score": evidence["score"],
            "confidence": evidence["confidence"], "state": "HORIZON_SPECIFIC",
            "metadata": evidence.get("metadata") if isinstance(evidence.get("metadata"), dict) else {}}


def _optional_channel(
    name: str,
    evidence: dict | None,
) -> DecisionChannel:

    evidence = evidence or {}

    if name == "NEWS" and "horizons" in evidence:
        horizons = evidence["horizons"]
        horizons = horizons if isinstance(horizons, dict) else {}
        horizons = {h: _news_horizon_evidence(horizons.get(h))
                    for h in (SHORT_TERM, MEDIUM_TERM, LONG_TERM)}
        return DecisionChannel(
            name="NEWS", score=None, state="HORIZON_SPECIFIC",
            confidence=0.0, available=any(isinstance(v, dict) and v.get("available") is True
                                          for v in horizons.values()),
            horizon_evidence=horizons,
            metadata=evidence.get("metadata") if isinstance(evidence.get("metadata"), dict) else {})

    if not bool(
        evidence.get(
            "available",
            False,
        )
    ):

        return DecisionChannel(
            name=name,

            score=None,

            state="UNAVAILABLE",

            confidence=0.0,

            available=False,

            reasons=(
                f"{name} evidence unavailable",
            ),
        )

    score = _number(
        evidence.get(
            "score"
        )
    )

    confidence = _clamp(
        _number(
            evidence.get(
                "confidence"
            ),
            0.0,
        )
        or 0.0
    )

    return DecisionChannel(
        name=name,

        score=(
            _clamp(
                score
            )
            if score is not None
            else None
        ),

        state=_upper(
            evidence.get(
                "state"
            )
        ),

        confidence=confidence,

        available=True,

        veto=bool(
            evidence.get(
                "veto",
                False,
            )
        ),

        reasons=tuple(
            str(item)
            for item in (
                evidence.get(
                    "reasons"
                )
                or ()
            )
        ),

        metadata=(
            evidence.get(
                "metadata"
            )
            or {}
        ),
    )


def _optional_prediction(
    name: str,
    channel: DecisionChannel,
) -> IndependentPrediction:

    if channel.horizon_evidence is not None:
        return IndependentPrediction(source=name, outlook="HORIZON_SPECIFIC",
            score=None, confidence=0.0, available=channel.available,
            metadata={**channel.metadata, "horizons": dict(channel.horizon_evidence)})

    if not channel.available:

        return IndependentPrediction(
            source=name,

            outlook="UNAVAILABLE",

            score=None,

            confidence=0.0,

            available=False,

            reasons=channel.reasons,
        )

    score = (
        channel.score
        if channel.score is not None
        else 50.0
    )

    if score >= 75:
        outlook = "STRONG_POSITIVE"

    elif score >= 60:
        outlook = "POSITIVE"

    elif score >= 40:
        outlook = "NEUTRAL"

    elif score >= 25:
        outlook = "NEGATIVE"

    else:
        outlook = "STRONG_NEGATIVE"

    return IndependentPrediction(
        source=name,

        outlook=outlook,

        score=channel.score,

        confidence=channel.confidence,

        available=True,

        reasons=channel.reasons,

        metadata=channel.metadata,
    )


# ============================================================
# Risk Intelligence
# ============================================================

def _risk_channel(
    record: dict,
) -> DecisionChannel:

    trade_plan = (
        record.get(
            "trade_plan"
        )
        or {}
    )

    status = _upper(
        trade_plan.get(
            "status"
        )
    )

    reason = _upper(
        trade_plan.get(
            "reason"
        )
    )

    rr1 = _number(
        trade_plan.get(
            "rr1"
        )
    )

    stop_percent = _number(
        trade_plan.get(
            "stop_percent"
        )
    )

    if status == "VALID":

        score = 65.0

        if rr1 is not None:

            if rr1 >= 3.0:
                score += 20.0

            elif rr1 >= 2.0:
                score += 12.0

            elif rr1 >= 1.5:
                score += 5.0

            else:
                score -= 15.0

        if stop_percent is not None:

            if stop_percent <= 5.0:
                score += 10.0

            elif stop_percent > 8.0:
                score -= 10.0

        return DecisionChannel(
            name="RISK",

            score=_clamp(
                score
            ),

            state="VALID",

            confidence=100.0,

            available=True,

            veto=False,

            reasons=(
                "Trade risk structure is valid",
            ),

            metadata={
                "rr1": rr1,
                "stop_percent": stop_percent,
                "reason": reason,
            },
        )

    if status == "WAIT_FOR_STRUCTURE":

        return DecisionChannel(
            name="RISK",

            score=None,

            state="WAIT_FOR_STRUCTURE",

            confidence=100.0,

            available=True,

            veto=True,

            reasons=(
                (
                    "Valid stop/invalidation "
                    "structure is not available"
                ),
                reason,
            ),

            metadata={
                "rr1": rr1,
                "stop_percent": stop_percent,
                "reason": reason,
            },
        )

    return DecisionChannel(
        name="RISK",

        score=None,

        state=status,

        confidence=100.0,

        available=True,

        veto=True,

        reasons=(
            (
                "Risk engine rejected setup: "
                f"{reason}"
            ),
        ),

        metadata={
            "rr1": rr1,
            "stop_percent": stop_percent,
            "reason": reason,
        },
    )
    
# ============================================================
# Horizon-Aware Fusion Policy
#
# IMPORTANT:
# These are research starting policies, NOT permanently fixed
# production truths.
#
# Later calibration:
# backtest -> OOS -> walk-forward -> paper/shadow -> approval
#
# Missing channels remain unavailable and contribute zero directional deviation.
# Their configured weight is never redistributed to other channels.
#
# Risk is intentionally NOT included in these weights.
# Risk is a gate/veto, not a bullish/bearish vote.
# ============================================================

HORIZON_WEIGHTS = {
    SHORT_TERM: {
        "TECHNICAL": 0.30,
        "MARKET_RS": 0.20,
        "SECTOR_RS": 0.15,
        "LEADERSHIP": 0.15,
        "FUNDAMENTAL_QUALITY": 0.04,
        "FUNDAMENTAL_TRAJECTORY": 0.05,
        "CASH_FLOW": 0.02,
        "CATALYST": 0.07,
        "NEWS": 0.02,
        "VALUATION": 0.00,
    },

    MEDIUM_TERM: {
        "TECHNICAL": 0.18,
        "MARKET_RS": 0.14,
        "SECTOR_RS": 0.12,
        "LEADERSHIP": 0.12,
        "FUNDAMENTAL_QUALITY": 0.12,
        "FUNDAMENTAL_TRAJECTORY": 0.13,
        "CASH_FLOW": 0.07,
        "CATALYST": 0.08,
        "NEWS": 0.02,
        "VALUATION": 0.02,
    },

    LONG_TERM: {
        "TECHNICAL": 0.05,
        "MARKET_RS": 0.05,
        "SECTOR_RS": 0.08,
        "LEADERSHIP": 0.07,
        "FUNDAMENTAL_QUALITY": 0.22,
        "FUNDAMENTAL_TRAJECTORY": 0.20,
        "CASH_FLOW": 0.15,
        "CATALYST": 0.07,
        "NEWS": 0.01,
        "VALUATION": 0.10,
    },
}


# ============================================================
# Horizon Configuration
# ============================================================

HORIZON_LABELS = {
    SHORT_TERM: "1-4_WEEKS",
    MEDIUM_TERM: "1-3_MONTHS",
    LONG_TERM: "6-12_MONTHS",
}


MINIMUM_FORECAST_COVERAGE = {
    SHORT_TERM: 55.0,
    MEDIUM_TERM: 55.0,
    LONG_TERM: 50.0,
}


# ============================================================
# Evidence Reliability
#
# Score contribution is reduced when the source itself has
# low confidence.
#
# Example:
# score = 90
# confidence = 50
#
# It should NOT influence the final forecast as strongly as
# score = 90, confidence = 100.
# ============================================================

def _effective_channel_score(
    channel: DecisionChannel,
) -> float | None:

    if (
        not channel.available
        or channel.score is None
    ):
        return None

    confidence_factor = (
        _clamp(
            channel.confidence
        )
        / 100.0
    )

    # Pull uncertain evidence toward neutral rather than
    # pretending that low-confidence evidence is fully valid.
    return (
        50.0
        + (
            channel.score - 50.0
        )
        * confidence_factor
    )


# ============================================================
# Forecast Outlook
# ============================================================

def _forecast_outlook(
    score: float | None,
    coverage: float,
    horizon: str,
) -> str:

    if score is None:
        return "INSUFFICIENT_EVIDENCE"

    minimum_coverage = (
        MINIMUM_FORECAST_COVERAGE[
            horizon
        ]
    )

    if coverage < minimum_coverage:
        return "LOW_EVIDENCE"

    if score >= 78.0:
        return "STRONGLY_BULLISH"

    if score >= 62.0:
        return "BULLISH"

    if score >= 45.0:
        return "NEUTRAL"

    if score >= 30.0:
        return "BEARISH"

    return "STRONGLY_BEARISH"


# ============================================================
# Scenario Probabilities
#
# IMPORTANT:
# These are V1 calibrated-style confidence distributions,
# NOT claims of real-world statistical calibration yet.
#
# Later the forecast evaluation system will replace/calibrate
# this mapping from actual historical prediction outcomes.
# ============================================================

def _scenario_probabilities(
    score: float | None,
    confidence: float,
) -> tuple[
    float | None,
    float | None,
    float | None,
]:

    if score is None:
        return (
            None,
            None,
            None,
        )

    score = _clamp(
        score
    )

    confidence_factor = (
        _clamp(
            confidence
        )
        / 100.0
    )

    directional_strength = (
        abs(
            score - 50.0
        )
        / 50.0
    )

    directional_strength *= (
        confidence_factor
    )

    directional_strength = min(
        directional_strength,
        1.0,
    )

    # Start from uncertainty-heavy distribution.
    bull = 30.0
    base = 40.0
    bear = 30.0

    shift = (
        directional_strength
        * 25.0
    )

    if score > 50.0:

        bull += shift
        bear -= shift * 0.70
        base -= shift * 0.30

    elif score < 50.0:

        bear += shift
        bull -= shift * 0.70
        base -= shift * 0.30

    bull = max(
        5.0,
        bull,
    )

    base = max(
        10.0,
        base,
    )

    bear = max(
        5.0,
        bear,
    )

    total = (
        bull
        + base
        + bear
    )

    bull = (
        bull
        / total
        * 100.0
    )

    base = (
        base
        / total
        * 100.0
    )

    bear = (
        bear
        / total
        * 100.0
    )

    return (
        round(
            bull,
            2,
        ),
        round(
            base,
            2,
        ),
        round(
            bear,
            2,
        ),
    )


# ============================================================
# Horizon Forecast Builder
# ============================================================

def _build_horizon_forecast(
    horizon: str,
    channels: dict[
        str,
        DecisionChannel,
    ],
) -> HorizonForecast:

    news = channels.get("NEWS")
    if news is not None and news.horizon_evidence is not None:
        # Presence of the horizon contract disables scalar fallback, including
        # for missing/malformed horizon entries.
        evidence = _news_horizon_evidence(news.horizon_evidence.get(horizon))
        channels = {**channels, "NEWS": _optional_channel("NEWS", evidence)}

    weights = (
        HORIZON_WEIGHTS[
            horizon
        ]
    )

    total_configured_weight = fsum(
        weight
        for weight in weights.values()
        if weight > 0.0
    )

    channel_audit: dict[str, Any] = {}

    directional_terms = []
    confidence_terms = []
    available_weights = []

    contributions: dict[
        str,
        float,
    ] = {}

    reasons: list[str] = []

    for (
        channel_name,
        weight,
    ) in weights.items():

        channel = channels.get(channel_name)
        effective = _effective_channel_score(channel) if channel is not None else None
        channel_audit[channel_name] = {
            "configured_weight": weight,
            "available": effective is not None,
            "state": channel.state if effective is not None else "UNAVAILABLE",
            "raw_score": channel.score if channel is not None else None,
            "confidence": channel.confidence if channel is not None else None,
            "effective_score": effective,
            "directional_contribution": weight * (effective - 50.0) if effective is not None else 0.0,
            "coverage_contribution": weight if effective is not None else 0.0,
            "raw_score_coefficient": weight * _clamp(channel.confidence) / 100.0
                if effective is not None else 0.0,
        }

        if weight <= 0.0:
            continue

        channel = channels.get(
            channel_name
        )

        if channel is None:
            continue

        effective_score = (
            _effective_channel_score(
                channel
            )
        )

        if effective_score is None:
            continue

        available_weights.append(weight)

        directional_terms.append(
            (effective_score - 50.0)
            * weight
        )

        confidence_terms.append(
            _clamp(
                channel.confidence
            )
            * weight
        )

        contributions[
            channel_name
        ] = round(
            (effective_score - 50.0)
            * weight,
            2,
        )

    available_weight = fsum(available_weights)
    weighted_score = fsum(directional_terms)
    confidence_weighted_sum = fsum(confidence_terms)

    if (
        available_weight <= 0.0
        or total_configured_weight <= 0.0
    ):

        return HorizonForecast(
            horizon=horizon,

            score=None,

            outlook=(
                "INSUFFICIENT_EVIDENCE"
            ),

            confidence=0.0,

            evidence_coverage=0.0,

            bull_probability=None,

            base_probability=None,

            bear_probability=None,

            contributions={},
            channel_audit=channel_audit,

            reasons=(
                "No usable evidence for horizon",
            ),
        )

    score = (
        50.0 + weighted_score
    )

    coverage = (
        available_weight
        / total_configured_weight
        * 100.0
    )

    evidence_confidence = (
        confidence_weighted_sum
        / available_weight
    )

    # Final confidence is intentionally reduced when evidence
    # coverage is incomplete.
    # Algebraically identical to observed confidence * coverage / 100;
    # avoid an unnecessary divide/multiply round trip at exact thresholds.
    forecast_confidence = confidence_weighted_sum / total_configured_weight

    score = _clamp(
        score
    )

    coverage = _clamp(
        coverage
    )

    forecast_confidence = _clamp(
        forecast_confidence
    )

    outlook = _forecast_outlook(
        score=score,
        coverage=coverage,
        horizon=horizon,
    )

    (
        bull_probability,
        base_probability,
        bear_probability,
    ) = _scenario_probabilities(
        score=score,
        confidence=forecast_confidence,
    )

    if coverage < (
        MINIMUM_FORECAST_COVERAGE[
            horizon
        ]
    ):

        reasons.append(
            (
                "Evidence coverage below "
                f"{horizon} policy threshold"
            )
        )

    strongest = sorted(
        contributions.items(),
        key=lambda item: abs(
            item[1]
        ),
        reverse=True,
    )[:3]

    for (
        channel_name,
        contribution,
    ) in strongest:

        reasons.append(
            (
                f"{channel_name} contribution "
                f"{contribution:.2f}"
            )
        )

    return HorizonForecast(
        horizon=horizon,

        score=score,

        outlook=outlook,

        confidence=forecast_confidence,

        evidence_coverage=coverage,

        bull_probability=(
            bull_probability
        ),

        base_probability=(
            base_probability
        ),

        bear_probability=(
            bear_probability
        ),

        contributions=(
            contributions
        ),
        channel_audit=channel_audit,
        observed_evidence_confidence=round(evidence_confidence, 2),

        reasons=tuple(
            reasons
        ),
    )


# ============================================================
# Cross-Horizon Main Intelligence Score
#
# This is NOT the entry decision.
#
# It summarizes the three independent horizons.
# Entry decision still goes through:
#
# data quality -> conflicts -> technical structure ->
# risk/invalidation -> timing -> final state
# ============================================================

MAIN_HORIZON_WEIGHTS = {
    SHORT_TERM: 0.45,
    MEDIUM_TERM: 0.35,
    LONG_TERM: 0.20,
}


def _main_intelligence_score(
    forecasts: dict[
        str,
        HorizonForecast,
    ],
) -> tuple[
    float | None,
    float,
    dict[str, float],
]:

    available_weight = 0.0

    directional_terms = []
    confidence_terms = []

    contributions: dict[
        str,
        float,
    ] = {}

    for (
        horizon,
        weight,
    ) in MAIN_HORIZON_WEIGHTS.items():

        forecast = forecasts.get(
            horizon
        )

        if (
            forecast is None
            or forecast.score is None
        ):
            continue

        # Low-coverage forecast should have less influence.
        reliability = (
            forecast.confidence
            / 100.0
        )

        effective_weight = (
            weight
            * reliability
        )

        if effective_weight <= 0.0:
            continue

        directional_terms.append(
            (forecast.score - 50.0)
            * effective_weight
        )

        available_weight += (
            effective_weight
        )

        confidence_terms.append(
            forecast.confidence
            * weight
        )

        contributions[
            horizon
        ] = round(
            (forecast.score - 50.0)
            * effective_weight,
            2,
        )

    if available_weight <= 0.0:

        return (
            None,
            0.0,
            contributions,
        )

    score = (
        50.0 + fsum(directional_terms)
    )

    confidence = (
        fsum(confidence_terms)
        / fsum(
            MAIN_HORIZON_WEIGHTS.values()
        )
    )

    return (
        _clamp(score),
        _clamp(confidence),

        contributions,
    )


# ============================================================
# Evidence Conflict Detection
# ============================================================

def _detect_conflicts(
    channels: dict[
        str,
        DecisionChannel,
    ],
    forecasts: dict[
        str,
        HorizonForecast,
    ],
) -> tuple[str, ...]:

    conflicts: list[str] = []

    technical = channels[
        "TECHNICAL"
    ]

    market_rs = channels[
        "MARKET_RS"
    ]

    sector_rs = channels[
        "SECTOR_RS"
    ]

    fundamentals = channels[
        "FUNDAMENTAL_QUALITY"
    ]

    trajectory = channels[
        "FUNDAMENTAL_TRAJECTORY"
    ]

    cashflow = channels[
        "CASH_FLOW"
    ]

    if (
        technical.available
        and technical.state == "BULLISH"
        and market_rs.available
        and market_rs.score is not None
        and market_rs.score < 40.0
    ):

        conflicts.append(
            "BULLISH_TECHNICAL_BUT_WEAK_MARKET_RS"
        )

    if (
        technical.available
        and technical.state == "BULLISH"
        and sector_rs.available
        and sector_rs.score is not None
        and sector_rs.score < 40.0
    ):

        conflicts.append(
            "BULLISH_TECHNICAL_BUT_WEAK_SECTOR_RS"
        )

    if (
        technical.available
        and technical.state == "BEARISH"
        and fundamentals.available
        and fundamentals.score is not None
        and fundamentals.score >= 75.0
    ):

        conflicts.append(
            "STRONG_FUNDAMENTALS_BUT_BEARISH_TECHNICAL"
        )

    if (
        fundamentals.available
        and fundamentals.score is not None
        and fundamentals.score >= 70.0
        and trajectory.available
        and trajectory.state == "DETERIORATING"
    ):

        conflicts.append(
            "GOOD_FUNDAMENTAL_LEVEL_BUT_DETERIORATING_TRAJECTORY"
        )

    if (
        fundamentals.available
        and fundamentals.score is not None
        and fundamentals.score >= 70.0
        and cashflow.available
        and cashflow.score is not None
        and cashflow.score < 40.0
    ):

        conflicts.append(
            "GOOD_FUNDAMENTALS_BUT_WEAK_CASH_FLOW"
        )

    short_forecast = forecasts.get(
        SHORT_TERM
    )

    long_forecast = forecasts.get(
        LONG_TERM
    )

    if (
        short_forecast is not None
        and long_forecast is not None
        and short_forecast.score is not None
        and long_forecast.score is not None
    ):

        difference = (
            short_forecast.score
            - long_forecast.score
        )

        if difference >= 25.0:

            conflicts.append(
                "SHORT_TERM_STRONGER_THAN_LONG_TERM"
            )

        elif difference <= -25.0:

            conflicts.append(
                "LONG_TERM_STRONGER_THAN_SHORT_TERM"
            )

    return tuple(
        dict.fromkeys(
            conflicts
        )
    )


# ============================================================
# Data / Evidence Gate
# ============================================================

def _data_quality_gate(
    record: dict,
) -> tuple[
    bool,
    str | None,
]:

    # Preserve explicit upstream blocks.
    explicit_block = bool(
        record.get(
            "blocked",
            False,
        )
    )

    if explicit_block:

        return (
            False,
            "UPSTREAM_DATA_BLOCK",
        )

    data_status = _upper(
        record.get(
            "data_status"
        )
    )

    if data_status in {
        "BLOCK",
        "BLOCKED",
        "STALE",
        "INVALID",
        "UNAVAILABLE",
    }:

        return (
            False,
            (
                "DATA_QUALITY_"
                f"{data_status}"
            ),
        )

    freshness_status = _upper(
        record.get(
            "freshness_status"
        )
    )

    if freshness_status in {
        "STALE",
        "INVALID",
        "BLOCK",
        "BLOCKED",
    }:

        return (
            False,
            (
                "FRESHNESS_"
                f"{freshness_status}"
            ),
        )

    return (
        True,
        None,
    )


# ============================================================
# Final Decision Policy
#
# Key rule:
# Main intelligence score does NOT automatically mean BUY.
#
# BUY_READY requires:
# - acceptable data
# - valid risk structure
# - bullish technical structure
# - valid upstream setup
# - adequate short-term evidence
# - adequate RS confirmation
#
# Strong fundamentals can improve confidence/ranking but cannot
# manufacture a safe entry.
# ============================================================

def _final_decision(
    *,
    record: dict,
    channels: dict[
        str,
        DecisionChannel,
    ],
    forecasts: dict[
        str,
        HorizonForecast,
    ],
    main_score: float | None,
    main_confidence: float,
    conflicts: tuple[str, ...],
) -> tuple[
    str,
    str,
]:

    (
        data_ok,
        data_reason,
    ) = _data_quality_gate(
        record
    )

    if not data_ok:

        return (
            BLOCK,
            data_reason
            or "DATA_QUALITY_BLOCK",
        )

    risk = channels[
        "RISK"
    ]

    technical = channels[
        "TECHNICAL"
    ]

    market_rs = channels[
        "MARKET_RS"
    ]

    sector_rs = channels[
        "SECTOR_RS"
    ]

    fundamentals = channels[
        "FUNDAMENTAL_QUALITY"
    ]

    trajectory = channels[
        "FUNDAMENTAL_TRAJECTORY"
    ]

    cashflow = channels[
        "CASH_FLOW"
    ]

    short_forecast = forecasts[
        SHORT_TERM
    ]

    medium_forecast = forecasts[
        MEDIUM_TERM
    ]

    legacy_decision = _upper(
        record.get(
            "decision"
        )
    )

    # --------------------------------------------------------
    # Risk has absolute entry veto.
    # --------------------------------------------------------

    if (
        risk.state
        == "WAIT_FOR_STRUCTURE"
    ):

        if record.get("technical_v2"):
            state = record.get("trade_plan", {}).get("execution_state", NO_VALID_SETUP)
            return state, record.get("trade_plan", {}).get("reason", "NO_EXECUTABLE_SETUP")

        return (
            NO_VALID_SETUP,
            "VALID_RISK_STRUCTURE_NOT_AVAILABLE",
        )

    if risk.veto:

        return (
            NO_VALID_SETUP,
            "RISK_ENGINE_VETO",
        )

    # --------------------------------------------------------
    # Upstream technical setup remains a safety gate.
    # --------------------------------------------------------

    if legacy_decision == "REJECT":

        return (
            AVOID,
            "UPSTREAM_SETUP_REJECTED",
        )

    if not technical.available:

        return (
            WATCH,
            "TECHNICAL_EVIDENCE_NOT_AVAILABLE",
        )

    if technical.state == "BEARISH":

        return (
            AVOID,
            "BEARISH_TECHNICAL_STRUCTURE",
        )

    # --------------------------------------------------------
    # Fundamental caution.
    #
    # Strong historical score alone is not enough.
    # Direction / cash flow matter.
    # --------------------------------------------------------

    severe_fundamental_caution = (
        fundamentals.available
        and fundamentals.score is not None
        and fundamentals.score < 35.0
        and trajectory.available
        and trajectory.state
        == "DETERIORATING"
    )

    severe_cashflow_caution = (
        cashflow.available
        and cashflow.score is not None
        and cashflow.score < 30.0
        and trajectory.available
        and trajectory.state
        == "DETERIORATING"
    )

    if (
        severe_fundamental_caution
        or severe_cashflow_caution
    ):

        return (
            AVOID,
            "SEVERE_FUNDAMENTAL_RISK",
        )

    # --------------------------------------------------------
    # BUY_READY requires actual short-term confirmation.
    # Long-term fundamentals alone cannot produce BUY_READY.
    # --------------------------------------------------------

    market_rs_confirmed = (
        market_rs.available
        and market_rs.score is not None
        and market_rs.score >= 55.0
    )

    sector_rs_confirmed = (
        sector_rs.available
        and sector_rs.score is not None
        and sector_rs.score >= 50.0
    )

    short_term_confirmed = (
        short_forecast.score is not None
        and short_forecast.score >= 62.0
        and short_forecast.evidence_coverage
        >= MINIMUM_FORECAST_COVERAGE[
            SHORT_TERM
        ]
    )

    medium_term_supportive = (
        medium_forecast.score is not None
        and medium_forecast.score >= 50.0
    )

    if (
        legacy_decision == "QUALIFIED"
        and risk.state == "VALID"
        and technical.state == "BULLISH"
        and short_term_confirmed
        and market_rs_confirmed
        and sector_rs_confirmed
        and main_score is not None
        and main_score >= 60.0
        and main_confidence >= 50.0
    ):

        if medium_term_supportive:

            return (
                BUY_READY,
                "MULTI_HORIZON_CONFIRMATION",
            )

        return (
            WAIT_FOR_PULLBACK,
            "SHORT_TERM_VALID_MEDIUM_TERM_MIXED",
        )

    # --------------------------------------------------------
    # Bullish structure but RS confirmation missing.
    # --------------------------------------------------------

    if (
        technical.state == "BULLISH"
        and risk.state == "VALID"
        and short_forecast.score is not None
        and short_forecast.score >= 55.0
        and (
            not market_rs_confirmed
            or not sector_rs_confirmed
        )
    ):

        return (
            WATCH if record.get("technical_v2") else WAIT_FOR_BREAKOUT,
            "RELATIVE_STRENGTH_CONFIRMATION_PENDING",
        )

    # --------------------------------------------------------
    # Strong setup but timing not strong enough for BUY_READY.
    # --------------------------------------------------------

    if (
        technical.state == "BULLISH"
        and risk.state == "VALID"
        and main_score is not None
        and main_score >= 55.0
    ):

        return (
            WAIT_FOR_PULLBACK,
            "ENTRY_TIMING_NOT_OPTIMAL",
        )

    # --------------------------------------------------------
    # Watchlist behavior.
    # --------------------------------------------------------

    if legacy_decision == "WATCHLIST":

        return (
            WATCH,
            "SETUP_REQUIRES_MORE_CONFIRMATION",
        )

    if (
        main_score is not None
        and main_score >= 45.0
    ):

        return (
            WATCH,
            "MIXED_OR_INCOMPLETE_CONFIRMATION",
        )

    return (
        AVOID,
        "INSUFFICIENT_EVIDENCE_SUPPORT",
    )


# ============================================================
# Main Scenario Probabilities
# ============================================================

def _main_probabilities(
    forecasts: dict[
        str,
        HorizonForecast,
    ],
) -> dict:

    result = {}

    for (
        horizon,
        forecast,
    ) in forecasts.items():

        result[horizon] = {
            "bull": (
                forecast.bull_probability
            ),

            "base": (
                forecast.base_probability
            ),

            "bear": (
                forecast.bear_probability
            ),
        }

    return result


# ============================================================
# Independent Prediction Builder
# ============================================================

def _build_independent_predictions(
    channels: dict[
        str,
        DecisionChannel,
    ],
) -> dict:

    technical_prediction = (
        _technical_prediction(
            channels[
                "TECHNICAL"
            ]
        )
    )

    market_rs_prediction = (
        _relative_strength_prediction(
            "MARKET_RS",
            channels[
                "MARKET_RS"
            ],
        )
    )

    sector_rs_prediction = (
        _relative_strength_prediction(
            "SECTOR_RS",
            channels[
                "SECTOR_RS"
            ],
        )
    )

    leadership_prediction = (
        _leadership_prediction(
            channels[
                "LEADERSHIP"
            ]
        )
    )

    fundamental_prediction = (
        _fundamental_prediction(
            channels[
                "FUNDAMENTAL_QUALITY"
            ],
            channels[
                "FUNDAMENTAL_TRAJECTORY"
            ],
        )
    )

    cashflow_prediction = (
        _cashflow_prediction(
            channels[
                "CASH_FLOW"
            ]
        )
    )

    catalyst_prediction = (
        _optional_prediction(
            "CATALYST",
            channels[
                "CATALYST"
            ],
        )
    )

    news_prediction = (
        _optional_prediction(
            "NEWS",
            channels[
                "NEWS"
            ],
        )
    )

    valuation_prediction = (
        _optional_prediction(
            "VALUATION",
            channels[
                "VALUATION"
            ],
        )
    )

    return {
        "technical": (
            technical_prediction.as_dict()
        ),

        "market_relative_strength": (
            market_rs_prediction.as_dict()
        ),

        "sector_relative_strength": (
            sector_rs_prediction.as_dict()
        ),

        "leadership": (
            leadership_prediction.as_dict()
        ),

        "fundamental": (
            fundamental_prediction.as_dict()
        ),

        "cash_flow": (
            cashflow_prediction.as_dict()
        ),

        "catalyst": (
            catalyst_prediction.as_dict()
        ),

        "news": (
            news_prediction.as_dict()
        ),

        "valuation": (
            valuation_prediction.as_dict()
        ),
    }


# ============================================================
# Main Public Decision Engine
# ============================================================

def build_decision_engine_result(
    scan_record: dict,
    *,
    catalyst_evidence: dict | None = None,
    valuation_evidence: dict | None = None,
    news_evidence: dict | None = None,
) -> dict:

    if not isinstance(
        scan_record,
        dict,
    ):

        raise ValueError(
            "scan_record must be a dictionary"
        )

    # --------------------------------------------------------
    # 1. Independent evidence channels
    # --------------------------------------------------------

    technical = (
        _technical_channel(
            scan_record
        )
    )

    market_rs = (
        _relative_strength_channel(
            "MARKET_RS",
            scan_record.get(
                "market_rs"
            ),
        )
    )

    sector_rs = (
        _relative_strength_channel(
            "SECTOR_RS",
            scan_record.get(
                "sector_rs"
            ),
        )
    )

    leadership = (
        _leadership_channel(
            scan_record
        )
    )

    (
        fundamental_quality,
        fundamental_trajectory,
        cash_flow,
    ) = _fundamental_channels(
        scan_record
    )

    catalyst = (
        _optional_channel(
            "CATALYST",
            catalyst_evidence,
        )
    )

    news = (
        _optional_channel(
            "NEWS",
            news_evidence,
        )
    )

    valuation = (
        _optional_channel(
            "VALUATION",
            valuation_evidence,
        )
    )

    risk = (
        _risk_channel(
            scan_record
        )
    )

    channels = {
        "TECHNICAL": technical,

        "MARKET_RS": market_rs,

        "SECTOR_RS": sector_rs,

        "LEADERSHIP": leadership,

        "FUNDAMENTAL_QUALITY": (
            fundamental_quality
        ),

        "FUNDAMENTAL_TRAJECTORY": (
            fundamental_trajectory
        ),

        "CASH_FLOW": cash_flow,

        "CATALYST": catalyst,

        "NEWS": news,

        "VALUATION": valuation,

        "RISK": risk,
    }

    # --------------------------------------------------------
    # 2. Independent UI predictions
    # --------------------------------------------------------

    independent_predictions = (
        _build_independent_predictions(
            channels
        )
    )

    # --------------------------------------------------------
    # 3. Horizon-specific forecasts
    # --------------------------------------------------------

    short_forecast = (
        _build_horizon_forecast(
            SHORT_TERM,
            channels,
        )
    )

    medium_forecast = (
        _build_horizon_forecast(
            MEDIUM_TERM,
            channels,
        )
    )

    long_forecast = (
        _build_horizon_forecast(
            LONG_TERM,
            channels,
        )
    )

    forecasts = {
        SHORT_TERM: short_forecast,

        MEDIUM_TERM: medium_forecast,

        LONG_TERM: long_forecast,
    }

    # --------------------------------------------------------
    # 4. Main intelligence fusion
    # --------------------------------------------------------

    (
        main_score,
        main_confidence,
        horizon_contributions,
    ) = _main_intelligence_score(
        forecasts
    )

    # --------------------------------------------------------
    # 5. Conflict detection
    # --------------------------------------------------------

    conflicts = _detect_conflicts(
        channels=channels,
        forecasts=forecasts,
    )

    # --------------------------------------------------------
    # 6. Final actionable state
    # --------------------------------------------------------

    (
        decision_state,
        decision_reason,
    ) = _final_decision(
        record=scan_record,
        channels=channels,
        forecasts=forecasts,
        main_score=main_score,
        main_confidence=(
            main_confidence
        ),
        conflicts=conflicts,
    )

    # --------------------------------------------------------
    # 7. Audit information
    # --------------------------------------------------------

    vetoes = tuple(
        channel.name
        for channel
        in channels.values()
        if channel.veto
    )

    unavailable_channels = tuple(
        channel.name
        for channel
        in channels.values()
        if not channel.available
    )

    positive_channels = tuple(
        channel.name
        for channel
        in channels.values()
        if (
            channel.available
            and channel.score
            is not None
            and channel.score >= 65.0
        )
    )

    weak_channels = tuple(
        channel.name
        for channel
        in channels.values()
        if (
            channel.available
            and channel.score
            is not None
            and channel.score < 40.0
        )
    )

    # --------------------------------------------------------
    # 8. UI-ready main prediction
    # --------------------------------------------------------

    main_prediction = {
        "scoring_policy": "FIXED_WEIGHT_CONFIDENCE_DAMPED_DIRECTIONAL_ANCHOR_50",
        "horizon_audit": {
            horizon: {
                "configured_weight": weight,
                "available": forecasts[horizon].score is not None,
                "score": forecasts[horizon].score,
                "confidence": forecasts[horizon].confidence,
                "effective_coefficient": weight * forecasts[horizon].confidence / 100.0
                    if forecasts[horizon].score is not None else 0.0,
                "directional_contribution": horizon_contributions.get(horizon, 0.0),
            } for horizon, weight in MAIN_HORIZON_WEIGHTS.items()
        },
        "decision": decision_state,

        "reason": decision_reason,

        "score": round(main_score, 2) if main_score is not None else None,

        "confidence": (
            round(main_confidence, 2)
        ),

        "short_term": (
            short_forecast.as_dict()
        ),

        "medium_term": (
            medium_forecast.as_dict()
        ),

        "long_term": (
            long_forecast.as_dict()
        ),

        "scenario_probabilities": (
            _main_probabilities(
                forecasts
            )
        ),

        "conflicts": conflicts,

        "risk_gate": {
            "status": risk.state,

            "veto": risk.veto,

            "reasons": (
                risk.reasons
            ),
        },
    }

    # --------------------------------------------------------
    # 9. Complete auditable result
    # --------------------------------------------------------

    return {
        "model_version": (
            DECISION_MODEL_VERSION
        ),

        "policy_version": (
            DECISION_POLICY_VERSION
        ),

        "decision_state": (
            decision_state
        ),

        "decision_reason": (
            decision_reason
        ),

        # Compatibility with V1 callers.
        "decision_score": (
            round(main_score, 2) if main_score is not None else None
        ),

        "decision_coverage": (
            round(short_forecast.evidence_coverage, 2)
        ),

        "main_prediction": (
            main_prediction
        ),

        "independent_predictions": (
            independent_predictions
        ),

        "forecasts": {
            SHORT_TERM: (
                short_forecast.as_dict()
            ),

            MEDIUM_TERM: (
                medium_forecast.as_dict()
            ),

            LONG_TERM: (
                long_forecast.as_dict()
            ),
        },

        "channels": {
            name: channel.as_dict()

            for (
                name,
                channel,
            )
            in channels.items()
        },

        "horizon_contributions": (
            horizon_contributions
        ),

        "conflicts": conflicts,

        "positive_channels": (
            positive_channels
        ),

        "weak_channels": (
            weak_channels
        ),

        "unavailable_channels": (
            unavailable_channels
        ),

        "vetoes": vetoes,

        # ----------------------------------------------------
        # Preserve old scanner result for audit/backward
        # compatibility.
        # ----------------------------------------------------

        "legacy_decision": (
            scan_record.get(
                "decision"
            )
        ),

        "legacy_reason": (
            scan_record.get(
                "reason"
            )
        ),

        # ----------------------------------------------------
        # Trade structure
        # ----------------------------------------------------

        "entry_price": (
            scan_record.get(
                "entry_price"
            )
        ),

        "stop_price": (
            scan_record.get(
                "stop_price"
            )
        ),

        "target1": (
            scan_record.get(
                "target1"
            )
        ),

        "target2": (
            scan_record.get(
                "target2"
            )
        ),

        "quantity": (
            scan_record.get(
                "quantity"
            )
        ),

        "actual_risk": (
            scan_record.get(
                "actual_risk"
            )
        ),
    }


# ============================================================
# Scanner Compatibility Wrapper
# ============================================================

def apply_decision_engine(
    scan_record: dict,
    *,
    catalyst_evidence: dict | None = None,
    valuation_evidence: dict | None = None,
    news_evidence: dict | None = None,
) -> dict:

    result = dict(
        scan_record
    )

    decision_engine = (
        build_decision_engine_result(
            scan_record,

            catalyst_evidence=(
                catalyst_evidence
            ),

            valuation_evidence=(
                valuation_evidence
            ),

            news_evidence=(
                news_evidence
            ),
        )
    )

    # Full decision audit
    result[
        "decision_engine"
    ] = decision_engine

    # --------------------------------------------------------
    # UI-facing fields
    # --------------------------------------------------------

    result[
        "decision_state"
    ] = decision_engine[
        "decision_state"
    ]
    result["execution_status"] = decision_engine["decision_state"]
    result["legacy_decision"] = scan_record.get("decision")

    result[
        "decision_reason"
    ] = decision_engine[
        "decision_reason"
    ]

    result[
        "decision_score"
    ] = decision_engine[
        "decision_score"
    ]

    result[
        "decision_coverage"
    ] = decision_engine[
        "decision_coverage"
    ]

    result[
        "main_prediction"
    ] = decision_engine[
        "main_prediction"
    ]

    result[
        "independent_predictions"
    ] = decision_engine[
        "independent_predictions"
    ]

    result[
        "forecasts"
    ] = decision_engine[
        "forecasts"
    ]

    result[
        "decision_conflicts"
    ] = decision_engine[
        "conflicts"
    ]

    # IMPORTANT:
    #
    # Do NOT overwrite:
    #
    # result["decision"]
    # result["reason"]
    #
    # Existing QUALIFIED / WATCHLIST / REJECT behavior remains
    # intact for backward compatibility with scanner/tests.

    return result
