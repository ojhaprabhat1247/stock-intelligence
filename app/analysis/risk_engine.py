import math


def calculate_position_size(
    capital: float,
    risk_percent: float,
    entry_price: float,
    stop_price: float,
) -> dict:

    if not all(math.isfinite(v) for v in (capital, risk_percent, entry_price, stop_price)):
        raise ValueError("Sizing inputs must be finite.")
    if capital <= 0:
        raise ValueError(
            "Capital must be greater than zero."
        )

    if risk_percent <= 0:
        raise ValueError(
            "Risk percent must be greater than zero."
        )

    if entry_price <= 0:
        raise ValueError(
            "Entry price must be greater than zero."
        )

    if stop_price <= 0:
        raise ValueError(
            "Stop price must be greater than zero."
        )

    if stop_price >= entry_price:
        raise ValueError(
            "For a long trade, stop price must be below entry price."
        )

    risk_amount = capital * (
        risk_percent / 100
    )
    if not math.isfinite(risk_amount):
        raise ValueError("Risk budget must be finite.")

    risk_per_share = (
        entry_price - stop_price
    )

    quantity = min(math.floor(risk_amount / risk_per_share),
                   math.floor(capital / entry_price))

    position_value = (
        quantity * entry_price
    )

    actual_risk = (
        quantity * risk_per_share
    )

    return {
        "capital": capital,
        "risk_percent": risk_percent,
        "risk_amount": risk_amount,
        "entry_price": entry_price,
        "stop_price": stop_price,
        "risk_per_share": risk_per_share,
        "quantity": quantity,
        "position_value": position_value,
        "actual_risk": actual_risk,
    }


def calculate_risk_reward(
    entry_price: float,
    stop_price: float,
    target_price: float,
) -> dict:

    if entry_price <= 0:
        raise ValueError(
            "Entry price must be greater than zero."
        )

    if stop_price <= 0:
        raise ValueError(
            "Stop price must be greater than zero."
        )

    if target_price <= 0:
        raise ValueError(
            "Target price must be greater than zero."
        )

    if stop_price >= entry_price:
        raise ValueError(
            "For a long trade, stop price must be below entry price."
        )

    if target_price <= entry_price:
        raise ValueError(
            "For a long trade, target price must be above entry price."
        )

    risk = (
        entry_price - stop_price
    )

    reward = (
        target_price - entry_price
    )

    risk_reward_ratio = (
        reward / risk
    )

    return {
        "risk": risk,
        "reward": reward,
        "risk_reward_ratio": risk_reward_ratio,
    }
    
def calculate_structure_stop(
    entry_price: float,
    recent_swing_low: float,
    atr: float,
    atr_buffer: float = 0.25,
    max_stop_percent: float = 8.0,
) -> dict:

    if entry_price <= 0:
        raise ValueError(
            "Entry price must be greater than zero."
        )

    if recent_swing_low <= 0:
        raise ValueError(
            "Swing low must be greater than zero."
        )

    if atr <= 0:
        raise ValueError(
            "ATR must be greater than zero."
        )

    if atr_buffer < 0:
        raise ValueError(
            "ATR buffer cannot be negative."
        )

    if max_stop_percent <= 0:
        raise ValueError(
            "Maximum stop percent must be greater than zero."
        )

    if recent_swing_low >= entry_price:
        raise ValueError(
            "Swing low must be below entry price."
        )

    # Stop slightly below the structural swing low.
    stop_price = (
        recent_swing_low
        - (atr * atr_buffer)
    )

    if stop_price <= 0:
        raise ValueError(
            "Calculated stop price is invalid."
        )

    stop_distance = (
        entry_price - stop_price
    )

    stop_percent = (
        stop_distance / entry_price
    ) * 100

    if stop_percent > max_stop_percent:
        status = "REJECT_TOO_WIDE"
    else:
        status = "VALID"

    return {
        "entry_price": entry_price,
        "swing_low": recent_swing_low,
        "atr": atr,
        "atr_buffer": atr_buffer,
        "stop_price": stop_price,
        "stop_distance": stop_distance,
        "stop_percent": stop_percent,
        "status": status,
    }
    
def calculate_trade_plan(
    capital: float,
    risk_percent: float,
    entry_price: float,
    recent_swing_low: float,
    atr: float,
    atr_buffer: float = 0.25,
    max_stop_percent: float = 8.0,
    target1_r: float = 2.0,
    target2_r: float = 3.0,
    minimum_rr: float = 2.0,
) -> dict:

    if target1_r <= 0 or target2_r <= 0:
        raise ValueError(
            "Target R multiples must be greater than zero."
        )

    if target2_r <= target1_r:
        raise ValueError(
            "Target 2 must be greater than Target 1."
        )

    if minimum_rr <= 0:
        raise ValueError(
            "Minimum risk-reward must be greater than zero."
        )

    # -----------------------------
    # 1. Structure-based stop
    # -----------------------------

    stop_result = calculate_structure_stop(
        entry_price=entry_price,
        recent_swing_low=recent_swing_low,
        atr=atr,
        atr_buffer=atr_buffer,
        max_stop_percent=max_stop_percent,
    )

    if stop_result["status"] != "VALID":
        return {
            "status": "REJECT",
            "reason": stop_result["status"],
            "stop": stop_result,
        }

    stop_price = stop_result["stop_price"]

    # -----------------------------
    # 2. Position sizing
    # -----------------------------

    position = calculate_position_size(
        capital=capital,
        risk_percent=risk_percent,
        entry_price=entry_price,
        stop_price=stop_price,
    )

    if position["quantity"] <= 0:
        return {
            "status": "REJECT",
            "reason": "ZERO_POSITION_SIZE",
            "stop": stop_result,
            "position": position,
        }

    # -----------------------------
    # 3. Targets using R multiples
    # -----------------------------

    risk_per_share = position[
        "risk_per_share"
    ]

    target1 = (
        entry_price
        + (risk_per_share * target1_r)
    )

    target2 = (
        entry_price
        + (risk_per_share * target2_r)
    )

    # -----------------------------
    # 4. Risk / Reward validation
    # -----------------------------

    rr1 = calculate_risk_reward(
        entry_price,
        stop_price,
        target1,
    )

    rr2 = calculate_risk_reward(
        entry_price,
        stop_price,
        target2,
    )

    if rr1["risk_reward_ratio"] < minimum_rr:
        return {
            "status": "REJECT",
            "reason": "INSUFFICIENT_RISK_REWARD",
            "stop": stop_result,
            "position": position,
            "target1": target1,
            "target2": target2,
            "rr1": rr1,
            "rr2": rr2,
        }

    return {
        "status": "VALID",
        "reason": None,

        "entry_price": entry_price,
        "stop_price": stop_price,

        "target1": target1,
        "target2": target2,

        "target1_r": target1_r,
        "target2_r": target2_r,

        "rr1": rr1["risk_reward_ratio"],
        "rr2": rr2["risk_reward_ratio"],

        "quantity": position["quantity"],
        "position_value": position["position_value"],

        "allowed_risk": position["risk_amount"],
        "actual_risk": position["actual_risk"],

        "stop_percent": stop_result["stop_percent"],
    }
