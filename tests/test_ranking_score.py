import pytest

from app.analysis.ranking_score import (
    calculate_ranking_score,
)


def test_top_tier_score():
    technical = {
        "quality": "STRONG",
        "bias": "BULLISH",
    }

    opportunity = {
        "opportunity": "HIGH",
        "leader_score": 95,
        "conflict": False,
    }

    trade_plan = {
        "status": "VALID",
        "rr1": 3.0,
        "stop_percent": 2.5,
    }

    result = calculate_ranking_score(
        technical,
        opportunity,
        trade_plan,
    )

    assert result["score"] >= 80
    assert result["classification"] == "TOP_TIER"


def test_strong_classification():
    technical = {
        "quality": "MODERATE",
        "bias": "BULLISH",
    }

    opportunity = {
        "opportunity": "MODERATE",
        "leader_score": 80,
        "conflict": False,
    }

    trade_plan = {
        "status": "VALID",
        "rr1": 2.5,
        "stop_percent": 4.0,
    }

    result = calculate_ranking_score(
        technical,
        opportunity,
        trade_plan,
    )

    assert result["classification"] == "STRONG"


def test_watchlist_classification():
    technical = {
        "quality": "WEAK",
        "bias": "NEUTRAL",
    }

    opportunity = {
        "opportunity": "WATCHLIST",
        "leader_score": 90,
        "conflict": False,
    }

    trade_plan = {
        "status": "VALID",
        "rr1": 2.0,
        "stop_percent": 4.0,
    }

    result = calculate_ranking_score(
        technical,
        opportunity,
        trade_plan,
    )

    assert result["classification"] == "WATCHLIST"


def test_low_classification():
    technical = {
        "quality": "WEAK",
        "bias": "NEUTRAL",
    }

    opportunity = {
        "opportunity": "LOW",
        "leader_score": 30,
        "conflict": False,
    }

    trade_plan = {
        "status": "VALID",
        "rr1": 1.0,
        "stop_percent": 7.0,
    }

    result = calculate_ranking_score(
        technical,
        opportunity,
        trade_plan,
    )

    assert result["classification"] == "LOW"


def test_risk_rejection_forces_zero_score():
    technical = {
        "quality": "STRONG",
        "bias": "BULLISH",
    }

    opportunity = {
        "opportunity": "HIGH",
        "leader_score": 100,
        "conflict": False,
    }

    trade_plan = {
        "status": "REJECT",
        "rr1": 5.0,
        "stop_percent": 2.0,
    }

    result = calculate_ranking_score(
        technical,
        opportunity,
        trade_plan,
    )

    assert result["score"] == 0
    assert result["classification"] == "REJECT"
    assert result["reason"] == "RISK_REJECTED"


def test_conflict_forces_rejection():
    technical = {
        "quality": "STRONG",
        "bias": "BULLISH",
    }

    opportunity = {
        "opportunity": "HIGH",
        "leader_score": 95,
        "conflict": True,
    }

    trade_plan = {
        "status": "VALID",
        "rr1": 3.0,
        "stop_percent": 2.0,
    }

    result = calculate_ranking_score(
        technical,
        opportunity,
        trade_plan,
    )

    assert result["score"] == 0
    assert result["classification"] == "REJECT"
    assert result["reason"] == "OPPORTUNITY_CONFLICT"


def test_leader_score_is_capped_at_100():
    technical = {
        "quality": "STRONG",
        "bias": "BULLISH",
    }

    opportunity = {
        "opportunity": "HIGH",
        "leader_score": 150,
        "conflict": False,
    }

    trade_plan = {
        "status": "VALID",
        "rr1": 3.0,
        "stop_percent": 2.0,
    }

    result = calculate_ranking_score(
        technical,
        opportunity,
        trade_plan,
    )

    assert result["leader_score"] == 100
    assert result["leader_points"] == 40


def test_negative_leader_score_is_capped_at_zero():
    technical = {
        "quality": "WEAK",
        "bias": "NEUTRAL",
    }

    opportunity = {
        "opportunity": "LOW",
        "leader_score": -50,
        "conflict": False,
    }

    trade_plan = {
        "status": "VALID",
        "rr1": 1.0,
        "stop_percent": 7.0,
    }

    result = calculate_ranking_score(
        technical,
        opportunity,
        trade_plan,
    )

    assert result["leader_score"] == 0
    assert result["leader_points"] == 0


@pytest.mark.parametrize(
    "rr, expected_points",
    [
        (3.0, 10.0),
        (2.5, 8.0),
        (2.0, 6.0),
        (1.5, 3.0),
        (1.0, 0.0),
    ],
)
def test_risk_reward_points(
    rr,
    expected_points,
):
    technical = {
        "quality": "STRONG",
        "bias": "BULLISH",
    }

    opportunity = {
        "opportunity": "MODERATE",
        "leader_score": 70,
        "conflict": False,
    }

    trade_plan = {
        "status": "VALID",
        "rr1": rr,
        "stop_percent": 4.0,
    }

    result = calculate_ranking_score(
        technical,
        opportunity,
        trade_plan,
    )

    assert result["rr_points"] == expected_points


@pytest.mark.parametrize(
    "stop_percent, expected_points",
    [
        (3.0, 5.0),
        (5.0, 4.0),
        (6.5, 2.0),
        (7.0, 1.0),
    ],
)
def test_stop_efficiency_points(
    stop_percent,
    expected_points,
):
    technical = {
        "quality": "STRONG",
        "bias": "BULLISH",
    }

    opportunity = {
        "opportunity": "MODERATE",
        "leader_score": 70,
        "conflict": False,
    }

    trade_plan = {
        "status": "VALID",
        "rr1": 2.0,
        "stop_percent": stop_percent,
    }

    result = calculate_ranking_score(
        technical,
        opportunity,
        trade_plan,
    )

    assert result["stop_points"] == expected_points