import pytest

from app.analysis.risk_engine import (
    calculate_structure_stop,
    calculate_position_size,
    calculate_risk_reward,
    calculate_trade_plan,
)


def test_full_valid_risk_pipeline():
    capital = 100000
    risk_percent = 0.5
    entry = 500
    swing_low = 480
    atr = 10

    stop = calculate_structure_stop(
        entry_price=entry,
        recent_swing_low=swing_low,
        atr=atr,
    )

    assert stop["status"] == "VALID"

    position = calculate_position_size(
        capital=capital,
        risk_percent=risk_percent,
        entry_price=entry,
        stop_price=stop["stop_price"],
    )

    assert position["quantity"] > 0
    assert (
        position["actual_risk"]
        <= position["risk_amount"]
    )

    target = (
        entry
        + (position["risk_per_share"] * 2)
    )

    rr = calculate_risk_reward(
        entry_price=entry,
        stop_price=stop["stop_price"],
        target_price=target,
    )

    assert rr["risk_reward_ratio"] == pytest.approx(
        2.0
    )

    plan = calculate_trade_plan(
        capital=capital,
        risk_percent=risk_percent,
        entry_price=entry,
        recent_swing_low=swing_low,
        atr=atr,
    )

    assert plan["status"] == "VALID"

    assert plan["quantity"] == position["quantity"]

    assert plan["stop_price"] == pytest.approx(
        stop["stop_price"]
    )

    assert plan["actual_risk"] <= plan["allowed_risk"]

    assert plan["rr1"] == pytest.approx(2.0)
    assert plan["rr2"] == pytest.approx(3.0)


def test_full_pipeline_rejects_excessive_stop():
    plan = calculate_trade_plan(
        capital=100000,
        risk_percent=0.5,
        entry_price=500,
        recent_swing_low=420,
        atr=20,
        max_stop_percent=8.0,
    )

    assert plan["status"] == "REJECT"
    assert plan["reason"] == "REJECT_TOO_WIDE"


def test_position_risk_never_exceeds_budget():
    plan = calculate_trade_plan(
        capital=250000,
        risk_percent=0.5,
        entry_price=725,
        recent_swing_low=700,
        atr=12,
    )

    assert plan["status"] == "VALID"

    expected_budget = (
        250000 * 0.005
    )

    assert plan["allowed_risk"] == pytest.approx(
        expected_budget
    )

    assert plan["actual_risk"] <= expected_budget


def test_targets_are_above_entry_and_ordered():
    plan = calculate_trade_plan(
        capital=100000,
        risk_percent=0.5,
        entry_price=500,
        recent_swing_low=480,
        atr=10,
    )

    assert plan["status"] == "VALID"

    assert plan["stop_price"] < plan["entry_price"]

    assert (
        plan["entry_price"]
        < plan["target1"]
        < plan["target2"]
    )