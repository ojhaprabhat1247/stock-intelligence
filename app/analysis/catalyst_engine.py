from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable


CATALYST_MODEL_VERSION = "catalyst-v1.3"

POSITIVE = "POSITIVE"
NEGATIVE = "NEGATIVE"
NEUTRAL = "NEUTRAL"
UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class CatalystEvent:
    event_id: str
    event_type: str
    direction: str
    materiality: float
    confidence: float
    published_at: datetime | None = None
    source: str | None = None
    title: str | None = None
    metadata: dict[str, Any] = field(
        default_factory=dict
    )


@dataclass(frozen=True)
class CatalystResult:
    available: bool
    score: float | None
    state: str
    confidence: float
    reasons: tuple[str, ...]
    metadata: dict[str, Any]

    def as_decision_evidence(
        self,
    ) -> dict[str, Any]:
        return {
            "available": self.available,
            "score": self.score,
            "state": self.state,
            "confidence": self.confidence,
            "reasons": self.reasons,
            "metadata": self.metadata,
        }


EVENT_IMPORTANCE = {
    "MAJOR_ORDER": 1.00,
    "CONTRACT_WIN": 0.95,
    "CAPACITY_EXPANSION": 0.85,
    "RESULTS": 0.90,
    "GUIDANCE": 0.90,
    "REGULATORY_APPROVAL": 0.90,
    "NEW_PRODUCT": 0.70,
    "PARTNERSHIP": 0.65,
    "MANAGEMENT_CHANGE": 0.45,
    "OTHER": 0.35,
}


def _clamp(
    value: float,
    low: float = 0.0,
    high: float = 100.0,
) -> float:
    return max(
        low,
        min(high, float(value)),
    )


def _upper(value: Any) -> str:
    if value is None:
        return UNKNOWN

    text = str(value).strip().upper()

    return text or UNKNOWN


def _age_days(
    published_at: datetime | None,
    now: datetime,
) -> float | None:
    if published_at is None:
        return None

    timestamp = published_at

    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(
            tzinfo=timezone.utc
        )

    current = now

    if current.tzinfo is None:
        current = current.replace(
            tzinfo=timezone.utc
        )

    return max(
        0.0,
        (
            current - timestamp
        ).total_seconds()
        / 86400.0,
    )


def _freshness_factor(
    age_days: float | None,
) -> float:
    if age_days is None:
        return 0.50

    if age_days <= 1:
        return 1.00

    if age_days <= 7:
        return 0.95

    if age_days <= 30:
        return 0.80

    if age_days <= 90:
        return 0.55

    if age_days <= 180:
        return 0.30

    return 0.10


def _direction_value(
    direction: str,
) -> float:
    direction = _upper(direction)

    if direction == POSITIVE:
        return 1.0

    if direction == NEGATIVE:
        return -1.0

    return 0.0


def _event_importance(
    event_type: str,
) -> float:
    return EVENT_IMPORTANCE.get(
        _upper(event_type),
        EVENT_IMPORTANCE["OTHER"],
    )


def _deduplicate_events(
    events: Iterable[CatalystEvent],
) -> list[CatalystEvent]:
    unique: dict[str, CatalystEvent] = {}

    for event in events:
        event_id = str(
            event.event_id
        ).strip()

        if not event_id:
            continue

        existing = unique.get(
            event_id
        )

        if existing is None:
            unique[event_id] = event
            continue

        existing_strength = (
            _clamp(
                existing.materiality
            )
            * _clamp(
                existing.confidence
            )
        )

        new_strength = (
            _clamp(
                event.materiality
            )
            * _clamp(
                event.confidence
            )
        )

        if new_strength > existing_strength:
            unique[event_id] = event

    return list(
        unique.values()
    )


def _state_from_score(
    score: float,
) -> str:
    if score >= 72.0:
        return "STRONG_POSITIVE"

    if score >= 57.0:
        return "POSITIVE"

    if score > 43.0:
        return "NEUTRAL"

    if score > 28.0:
        return "NEGATIVE"

    return "STRONG_NEGATIVE"


def analyze_catalysts(
    events: Iterable[CatalystEvent],
    *,
    now: datetime | None = None,
) -> CatalystResult:
    """
    Aggregate verified catalyst evidence.

    Important:
    Direction and evidence strength are separate.

    A single positive event does not automatically
    become a 100/100 catalyst. Materiality, source
    confidence, freshness and event importance control
    how far the signal can move away from neutral.
    """

    current_time = (
        now
        or datetime.now(
            timezone.utc
        )
    )

    unique_events = (
        _deduplicate_events(
            events
        )
    )

    if not unique_events:
        return CatalystResult(
            available=False,
            score=None,
            state="UNAVAILABLE",
            confidence=0.0,
            reasons=(
                "No verified catalyst evidence available",
            ),
            metadata={
                "model_version": (
                    CATALYST_MODEL_VERSION
                ),
                "event_count": 0,
            },
        )

    signed_strength = 0.0
    total_strength = 0.0
    confidence_weighted_strength = 0.0
    directional_strength = 0.0

    positive_strength = 0.0
    negative_strength = 0.0
    neutral_strength = 0.0

    positive_count = 0
    negative_count = 0
    neutral_count = 0

    event_audit: list[
        dict[str, Any]
    ] = []

    for event in unique_events:
        direction = _upper(
            event.direction
        )

        materiality = (
            _clamp(
                event.materiality
            )
            / 100.0
        )

        source_confidence = (
            _clamp(
                event.confidence
            )
            / 100.0
        )

        age = _age_days(
            event.published_at,
            current_time,
        )

        freshness = (
            _freshness_factor(
                age
            )
        )

        importance = (
            _event_importance(
                event.event_type
            )
        )

        effective_strength = (
            materiality
            * source_confidence
            * freshness
            * importance
        )

        direction_value = (
            _direction_value(
                direction
            )
        )

        signed_strength += (
            direction_value
            * effective_strength
        )

        total_strength += (
            effective_strength
        )
        confidence_weighted_strength += effective_strength * source_confidence

        if direction_value != 0.0:
            directional_strength += (
                effective_strength
            )

        if direction == POSITIVE:
            positive_count += 1
            positive_strength += (
                effective_strength
            )

        elif direction == NEGATIVE:
            negative_count += 1
            negative_strength += (
                effective_strength
            )

        else:
            neutral_count += 1
            neutral_strength += (
                effective_strength
            )

        event_audit.append(
            {
                "event_id": (
                    event.event_id
                ),
                "event_type": (
                    _upper(
                        event.event_type
                    )
                ),
                "direction": direction,
                "materiality": round(
                    materiality * 100.0,
                    2,
                ),
                "confidence": round(
                    source_confidence
                    * 100.0,
                    2,
                ),
                "age_days": (
                    round(age, 2)
                    if age is not None
                    else None
                ),
                "freshness_factor": (
                    freshness
                ),
                "importance_factor": (
                    importance
                ),
                "effective_strength": round(
                    effective_strength,
                    4,
                ),
                # Legacy audit key retained.
                "effective_weight": round(
                    effective_strength,
                    4,
                ),
                "source": event.source,
                "title": event.title,
                "metadata": dict(
                    event.metadata
                ),
            }
        )

    if total_strength <= 0.0:
        return CatalystResult(
            available=False,
            score=None,
            state="UNAVAILABLE",
            confidence=0.0,
            reasons=(
                "Catalyst events contained no usable evidence",
            ),
            metadata={
                "model_version": (
                    CATALYST_MODEL_VERSION
                ),
                "event_count": (
                    len(unique_events)
                ),
                "events": event_audit,
            },
        )

    # signed_strength already contains both direction
    # and evidence strength. This prevents a weak/old
    # single event from becoming +/-100.
    #
    # 0 strength => neutral 50.
    # Strong accumulated evidence moves progressively
    # toward the extremes.
    bounded_signed_strength = max(
        -1.0,
        min(
            1.0,
            signed_strength,
        ),
    )

    score = _clamp(
        50.0
        + bounded_signed_strength
        * 50.0
    )

    # Confidence describes how much usable evidence
    # exists, not merely whether the source itself
    # reported 100% confidence.
    #
    # Multiple independent material events can build
    # confidence, while one stale/modest event remains
    # appropriately limited.
    evidence_confidence = _clamp(
        total_strength * 100.0
    )
    # More events cannot raise confidence above their weighted source quality.
    # This remains a heuristic evidence score, never a price probability.
    source_quality_ceiling = (
        100.0 * confidence_weighted_strength / total_strength
        if total_strength > 0.0 else 0.0
    )
    evidence_confidence = min(evidence_confidence, source_quality_ceiling)

    # Contradictory directional evidence should reduce
    # confidence even when total event volume is high.
    if directional_strength > 0.0:
        directional_agreement = (
            abs(
                positive_strength
                - negative_strength
            )
            / directional_strength
        )
    else:
        directional_agreement = 0.0

    conflict_penalty = (
        0.50
        + 0.50
        * directional_agreement
    )

    evidence_confidence = _clamp(
        evidence_confidence
        * conflict_penalty
    )

    state = _state_from_score(
        score
    )

    reasons = (
        f"{positive_count} positive catalyst events",
        f"{negative_count} negative catalyst events",
        f"{neutral_count} neutral catalyst events",
        (
            "Effective catalyst evidence strength "
            f"{total_strength:.3f}"
        ),
        f"Catalyst state is {state}",
    )

    return CatalystResult(
        available=True,
        score=round(
            score,
            2,
        ),
        state=state,
        confidence=round(
            evidence_confidence,
            2,
        ),
        reasons=reasons,
        metadata={
            "confidence_kind": "HEURISTIC_EVIDENCE_QUALITY",
            "prediction_probability": None,
            "model_version": (
                CATALYST_MODEL_VERSION
            ),
            "event_count": (
                len(unique_events)
            ),
            "positive_count": (
                positive_count
            ),
            "negative_count": (
                negative_count
            ),
            "neutral_count": (
                neutral_count
            ),
            "positive_strength": round(
                positive_strength,
                4,
            ),
            "negative_strength": round(
                negative_strength,
                4,
            ),
            "neutral_strength": round(
                neutral_strength,
                4,
            ),
            "total_evidence_strength": round(
                total_strength,
                4,
            ),
            "directional_agreement": round(
                directional_agreement,
                4,
            ),
            "events": event_audit,
        },
    )
