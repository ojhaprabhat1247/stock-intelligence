import pytest

from app.analysis.risk_engine import (
    calculate_position_size,
    calculate_risk_reward,
    calculate_structure_stop,
    calculate_trade_plan,
)

def test_position_size_basic():
    result = calculate_position_size(
        capital=100000,
        risk_percent=0.5,
        entry_price=500,
        stop_price=480,
    )

    assert result["risk_amount"] == pytest.approx(500)
    assert result["risk_per_share"] == pytest.approx(20)
    assert result["quantity"] == 25
    assert result["position_value"] == pytest.approx(12500)
    assert result["actual_risk"] == pytest.approx(500)


def test_position_size_rounds_down():
    result = calculate_position_size(
        capital=100000,
        risk_percent=1.0,
        entry_price=333,
        stop_price=310,
    )

    assert result["quantity"] == 43

    assert result["actual_risk"] <= result["risk_amount"]


def test_invalid_capital_raises_error():
    with pytest.raises(ValueError):
        calculate_position_size(
            capital=0,
            risk_percent=1,
            entry_price=100,
            stop_price=90,
        )


def test_invalid_risk_percent_raises_error():
    with pytest.raises(ValueError):
        calculate_position_size(
            capital=100000,
            risk_percent=0,
            entry_price=100,
            stop_price=90,
        )


def test_stop_above_entry_raises_error():
    with pytest.raises(ValueError):
        calculate_position_size(
            capital=100000,
            risk_percent=1,
            entry_price=100,
            stop_price=105,
        )


def test_risk_reward_basic():
    result = calculate_risk_reward(
        entry_price=500,
        stop_price=480,
        target_price=560,
    )

    assert result["risk"] == pytest.approx(20)
    assert result["reward"] == pytest.approx(60)
    assert result["risk_reward_ratio"] == pytest.approx(3.0)


def test_target_below_entry_raises_error():
    with pytest.raises(ValueError):
        calculate_risk_reward(
            entry_price=500,
            stop_price=480,
            target_price=490,
        )


def test_risk_reward_invalid_stop_raises_error():
    with pytest.raises(ValueError):
        calculate_risk_reward(
            entry_price=500,
            stop_price=500,
            target_price=550,
        )
        
def test_structure_stop_basic():
    result = calculate_structure_stop(
        entry_price=500,
        recent_swing_low=480,
        atr=10,
        atr_buffer=0.25,
    )

    assert result["stop_price"] == pytest.approx(477.5)
    assert result["stop_distance"] == pytest.approx(22.5)
    assert result["stop_percent"] == pytest.approx(4.5)
    assert result["status"] == "VALID"


def test_structure_stop_rejects_too_wide():
    result = calculate_structure_stop(
        entry_price=500,
        recent_swing_low=430,
        atr=20,
        atr_buffer=0.25,
        max_stop_percent=8.0,
    )

    assert result["stop_percent"] > 8.0
    assert result["status"] == "REJECT_TOO_WIDE"


def test_structure_stop_invalid_swing_low():
    with pytest.raises(ValueError):
        calculate_structure_stop(
            entry_price=500,
            recent_swing_low=510,
            atr=10,
        )


def test_structure_stop_invalid_atr():
    with pytest.raises(ValueError):
        calculate_structure_stop(
            entry_price=500,
            recent_swing_low=480,
            atr=0,
        )


def test_structure_stop_invalid_buffer():
    with pytest.raises(ValueError):
        calculate_structure_stop(
            entry_price=500,
            recent_swing_low=480,
            atr=10,
            atr_buffer=-0.1,
        )


def test_structure_stop_invalid_max_percent():
    with pytest.raises(ValueError):
        calculate_structure_stop(
            entry_price=500,
            recent_swing_low=480,
            atr=10,
            max_stop_percent=0,
        )
        
def test_trade_plan_valid():
    result = calculate_trade_plan(
        capital=100000,
        risk_percent=0.5,
        entry_price=500,
        recent_swing_low=480,
        atr=10,
    )

    assert result["status"] == "VALID"

    assert result["stop_price"] == pytest.approx(
        477.5
    )

    assert result["quantity"] == 22

    assert result["target1"] == pytest.approx(
        545.0
    )

    assert result["target2"] == pytest.approx(
        567.5
    )

    assert result["rr1"] == pytest.approx(
        2.0
    )

    assert result["rr2"] == pytest.approx(
        3.0
    )

    assert result["actual_risk"] <= result[
        "allowed_risk"
    ]


def test_trade_plan_rejects_wide_stop():
    result = calculate_trade_plan(
        capital=100000,
        risk_percent=0.5,
        entry_price=500,
        recent_swing_low=430,
        atr=20,
        max_stop_percent=8.0,
    )

    assert result["status"] == "REJECT"

    assert result["reason"] == (
        "REJECT_TOO_WIDE"
    )


def test_trade_plan_rejects_zero_quantity():
    result = calculate_trade_plan(
        capital=100,
        risk_percent=0.1,
        entry_price=500,
        recent_swing_low=480,
        atr=10,
    )

    assert result["status"] == "REJECT"

    assert result["reason"] == (
        "ZERO_POSITION_SIZE"
    )


def test_trade_plan_invalid_target_order():
    with pytest.raises(ValueError):
        calculate_trade_plan(
            capital=100000,
            risk_percent=0.5,
            entry_price=500,
            recent_swing_low=480,
            atr=10,
            target1_r=3.0,
            target2_r=2.0,
        )


def test_trade_plan_invalid_target_r():
    with pytest.raises(ValueError):
        calculate_trade_plan(
            capital=100000,
            risk_percent=0.5,
            entry_price=500,
            recent_swing_low=480,
            atr=10,
            target1_r=0,
        )


def test_trade_plan_invalid_minimum_rr():
    with pytest.raises(ValueError):
        calculate_trade_plan(
            capital=100000,
            risk_percent=0.5,
            entry_price=500,
            recent_swing_low=480,
            atr=10,
            minimum_rr=0,
        )


def test_trade_plan_rejects_low_rr():
    result = calculate_trade_plan(
        capital=100000,
        risk_percent=0.5,
        entry_price=500,
        recent_swing_low=480,
        atr=10,
        target1_r=1.5,
        target2_r=3.0,
        minimum_rr=2.0,
    )

    assert result["status"] == "REJECT"

    assert result["reason"] == (
        "INSUFFICIENT_RISK_REWARD"
    )