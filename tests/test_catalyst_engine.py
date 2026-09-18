from datetime import datetime, timedelta, timezone

from app.analysis.catalyst_engine import (
    CATALYST_MODEL_VERSION,
    CatalystEvent,
    analyze_catalysts,
)


NOW = datetime(
    2026,
    9,
    17,
    12,
    0,
    tzinfo=timezone.utc,
)


def _event(
    event_id: str = "E1",
    event_type: str = "MAJOR_ORDER",
    direction: str = "POSITIVE",
    materiality: float = 90.0,
    confidence: float = 100.0,
    age_days: int = 0,
) -> CatalystEvent:
    return CatalystEvent(
        event_id=event_id,
        event_type=event_type,
        direction=direction,
        materiality=materiality,
        confidence=confidence,
        published_at=(
            NOW - timedelta(days=age_days)
        ),
        source="NSE_OFFICIAL",
        title="Test corporate announcement",
    )


def test_no_events_returns_unavailable():
    result = analyze_catalysts(
        [],
        now=NOW,
    )

    assert result.available is False
    assert result.score is None
    assert result.state == "UNAVAILABLE"
    assert result.confidence == 0.0
    assert result.metadata["event_count"] == 0


def test_strong_positive_order_is_detected():
    result = analyze_catalysts(
        [
            _event(
                event_type="MAJOR_ORDER",
                direction="POSITIVE",
                materiality=95.0,
                confidence=100.0,
            )
        ],
        now=NOW,
    )

    assert result.available is True
    assert 50.0 < result.score < 100.0
    assert result.state == "STRONG_POSITIVE"
    assert 0.0 < result.confidence <= 100.0


def test_strong_negative_event_is_detected():
    result = analyze_catalysts(
        [
            _event(
                event_type="GUIDANCE",
                direction="NEGATIVE",
                materiality=95.0,
                confidence=100.0,
            )
        ],
        now=NOW,
    )

    assert result.available is True
    assert 0.0 < result.score < 50.0
    assert result.state == "STRONG_NEGATIVE"


def test_neutral_event_produces_neutral_score():
    result = analyze_catalysts(
        [
            _event(
                direction="NEUTRAL",
                materiality=90.0,
                confidence=100.0,
            )
        ],
        now=NOW,
    )

    assert result.available is True
    assert result.score == 50.0
    assert result.state == "NEUTRAL"


def test_weak_positive_event_does_not_become_100():
    result = analyze_catalysts(
        [
            _event(
                materiality=20.0,
                confidence=50.0,
                age_days=100,
            )
        ],
        now=NOW,
    )

    assert result.available is True
    assert 50.0 < result.score < 60.0
    assert result.score != 100.0


def test_duplicate_event_is_counted_once():
    result = analyze_catalysts(
        [
            _event(
                event_id="NSE-123",
                materiality=60.0,
            ),
            _event(
                event_id="NSE-123",
                materiality=95.0,
            ),
        ],
        now=NOW,
    )

    assert result.available is True
    assert result.metadata["event_count"] == 1
    assert len(result.metadata["events"]) == 1


def test_duplicate_keeps_stronger_representation():
    result = analyze_catalysts(
        [
            _event(
                event_id="NSE-123",
                materiality=40.0,
                confidence=50.0,
            ),
            _event(
                event_id="NSE-123",
                materiality=95.0,
                confidence=100.0,
            ),
        ],
        now=NOW,
    )

    audit = result.metadata["events"][0]

    assert audit["materiality"] == 95.0
    assert audit["confidence"] == 100.0


def test_old_event_has_lower_effective_strength():
    fresh = analyze_catalysts(
        [
            _event(
                event_id="FRESH",
                age_days=0,
            )
        ],
        now=NOW,
    )

    old = analyze_catalysts(
        [
            _event(
                event_id="OLD",
                age_days=200,
            )
        ],
        now=NOW,
    )

    fresh_strength = (
        fresh.metadata["events"][0]
        ["effective_strength"]
    )

    old_strength = (
        old.metadata["events"][0]
        ["effective_strength"]
    )

    assert fresh_strength > old_strength
    assert fresh.score > old.score


def test_major_order_has_more_strength_than_other_event():
    major = analyze_catalysts(
        [
            _event(
                event_id="MAJOR",
                event_type="MAJOR_ORDER",
            )
        ],
        now=NOW,
    )

    other = analyze_catalysts(
        [
            _event(
                event_id="OTHER",
                event_type="OTHER",
            )
        ],
        now=NOW,
    )

    major_strength = (
        major.metadata["events"][0]
        ["effective_strength"]
    )

    other_strength = (
        other.metadata["events"][0]
        ["effective_strength"]
    )

    assert major_strength > other_strength
    assert major.score > other.score


def test_conflicting_events_reduce_confidence():
    positive_only = analyze_catalysts(
        [
            _event(
                event_id="POS",
                direction="POSITIVE",
                materiality=90.0,
            )
        ],
        now=NOW,
    )

    conflict = analyze_catalysts(
        [
            _event(
                event_id="POS",
                direction="POSITIVE",
                materiality=90.0,
            ),
            _event(
                event_id="NEG",
                direction="NEGATIVE",
                materiality=90.0,
            ),
        ],
        now=NOW,
    )

    assert conflict.available is True
    assert conflict.metadata["positive_count"] == 1
    assert conflict.metadata["negative_count"] == 1

    assert (
        conflict.metadata["directional_agreement"]
        < positive_only.metadata[
            "directional_agreement"
        ]
    )


def test_balanced_conflict_moves_score_toward_neutral():
    result = analyze_catalysts(
        [
            _event(
                event_id="POS",
                event_type="GUIDANCE",
                direction="POSITIVE",
                materiality=90.0,
            ),
            _event(
                event_id="NEG",
                event_type="GUIDANCE",
                direction="NEGATIVE",
                materiality=90.0,
            ),
        ],
        now=NOW,
    )

    assert result.available is True
    assert result.score == 50.0
    assert result.state == "NEUTRAL"


def test_low_confidence_reduces_signal_strength():
    high = analyze_catalysts(
        [
            _event(
                event_id="HIGH",
                confidence=100.0,
            )
        ],
        now=NOW,
    )

    low = analyze_catalysts(
        [
            _event(
                event_id="LOW",
                confidence=20.0,
            )
        ],
        now=NOW,
    )

    assert (
        high.metadata["events"][0]
        ["effective_strength"]
        >
        low.metadata["events"][0]
        ["effective_strength"]
    )

    assert high.score > low.score


def test_materiality_changes_signal_strength():
    high = analyze_catalysts(
        [
            _event(
                event_id="HIGH",
                materiality=100.0,
            )
        ],
        now=NOW,
    )

    low = analyze_catalysts(
        [
            _event(
                event_id="LOW",
                materiality=20.0,
            )
        ],
        now=NOW,
    )

    assert (
        high.metadata["events"][0]
        ["effective_strength"]
        >
        low.metadata["events"][0]
        ["effective_strength"]
    )

    assert high.score > low.score


def test_missing_timestamp_is_allowed_but_discounted():
    event = CatalystEvent(
        event_id="NO-TIME",
        event_type="CONTRACT_WIN",
        direction="POSITIVE",
        materiality=90.0,
        confidence=100.0,
        published_at=None,
        source="NSE_OFFICIAL",
    )

    result = analyze_catalysts(
        [event],
        now=NOW,
    )

    assert result.available is True

    audit = result.metadata["events"][0]

    assert audit["age_days"] is None
    assert 0.0 < audit["freshness_factor"] < 1.0


def test_decision_evidence_contract():
    result = analyze_catalysts(
        [_event()],
        now=NOW,
    )

    evidence = result.as_decision_evidence()

    assert evidence["available"] is True
    assert evidence["score"] == result.score
    assert evidence["state"] == result.state
    assert evidence["confidence"] == result.confidence
    assert evidence["reasons"]
    assert "model_version" in evidence["metadata"]


def test_catalyst_model_version_is_auditable():
    result = analyze_catalysts(
        [_event()],
        now=NOW,
    )

    assert (
        result.metadata["model_version"]
        == CATALYST_MODEL_VERSION
    )

    assert CATALYST_MODEL_VERSION == "catalyst-v1.3"


def test_score_and_confidence_are_always_bounded():
    result = analyze_catalysts(
        [
            _event(
                event_id="A",
                direction="POSITIVE",
                materiality=500.0,
                confidence=500.0,
            ),
            _event(
                event_id="B",
                direction="NEGATIVE",
                materiality=-100.0,
                confidence=-50.0,
            ),
        ],
        now=NOW,
    )

    assert result.available is True
    assert 0.0 <= result.score <= 100.0
    assert 0.0 <= result.confidence <= 100.0
