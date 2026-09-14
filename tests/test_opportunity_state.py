from app.analysis.opportunity_state import (
    analyze_opportunity_state,
)


def test_high_opportunity():
    technical = {
        "bias": "BULLISH",
        "quality": "STRONG",
    }

    leader = {
        "score": 88,
        "classification": "STRONG_LEADER",
    }

    result = analyze_opportunity_state(
        technical,
        leader,
    )

    assert result["opportunity"] == "HIGH"
    assert result["conflict"] is False


def test_moderate_opportunity():
    technical = {
        "bias": "BULLISH",
        "quality": "MODERATE",
    }

    leader = {
        "score": 70,
        "classification": "EMERGING_LEADER",
    }

    result = analyze_opportunity_state(
        technical,
        leader,
    )

    assert result["opportunity"] == "MODERATE"
    assert result["conflict"] is False


def test_watchlist_opportunity():
    technical = {
        "bias": "NEUTRAL",
        "quality": "WEAK",
    }

    leader = {
        "score": 55,
        "classification": "WATCHLIST",
    }

    result = analyze_opportunity_state(
        technical,
        leader,
    )

    assert result["opportunity"] == "WATCHLIST"


def test_bearish_leader_conflict_rejected():
    technical = {
        "bias": "BEARISH",
        "quality": "STRONG",
    }

    leader = {
        "score": 85,
        "classification": "STRONG_LEADER",
    }

    result = analyze_opportunity_state(
        technical,
        leader,
    )

    assert result["opportunity"] == "REJECT"
    assert result["conflict"] is True


def test_bullish_weak_leader_conflict_rejected():
    technical = {
        "bias": "BULLISH",
        "quality": "STRONG",
    }

    leader = {
        "score": 30,
        "classification": "WEAK",
    }

    result = analyze_opportunity_state(
        technical,
        leader,
    )

    assert result["opportunity"] == "REJECT"
    assert result["conflict"] is True


def test_low_opportunity():
    technical = {
        "bias": "BEARISH",
        "quality": "WEAK",
    }

    leader = {
        "score": 20,
        "classification": "WEAK",
    }

    result = analyze_opportunity_state(
        technical,
        leader,
    )

    assert result["opportunity"] == "LOW"
    assert result["conflict"] is False