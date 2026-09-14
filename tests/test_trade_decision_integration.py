import numpy as np
import pandas as pd

from app.indicators.technical import add_basic_indicators

from app.analysis.technical_state import (
    analyze_technical_state,
)

from app.analysis.relative_strength import (
    analyze_relative_strength,
    calculate_high_proximity,
    calculate_leadership_acceleration,
    calculate_emerging_leader_score,
)

from app.analysis.opportunity_state import (
    analyze_opportunity_state,
)

from app.analysis.risk_engine import (
    calculate_trade_plan,
)

from app.analysis.trade_decision import (
    make_trade_decision,
)


def make_stock_data(
    start: float,
    daily_trend: float,
    rows: int = 320,
) -> pd.DataFrame:

    i = np.arange(rows)

    close = (
        start
        + (i * daily_trend)
        + (4 * np.sin(2 * np.pi * i / 20))
    )

    return pd.DataFrame({
        "Open": close - 0.20,
        "High": close + 1.00,
        "Low": close - 1.00,
        "Close": close,
        "Volume": 100000 + (i * 200),
    })


def make_benchmark_data(
    start: float,
    daily_trend: float,
    rows: int = 320,
) -> pd.DataFrame:

    i = np.arange(rows)

    close = start + (i * daily_trend)

    return pd.DataFrame({
        "Close": close
    })


def test_full_pipeline_can_qualify_valid_trade():

    stock = make_stock_data(
        start=100,
        daily_trend=0.30,
    )

    market = make_benchmark_data(
        start=100,
        daily_trend=0.05,
    )

    sector = make_benchmark_data(
        start=100,
        daily_trend=0.10,
    )

    # -------------------------
    # Technical State
    # -------------------------

    stock_with_indicators = add_basic_indicators(
        stock
    )

    technical = analyze_technical_state(
        stock_with_indicators
    )

    # -------------------------
    # Relative Strength
    # -------------------------

    market_strength = analyze_relative_strength(
        stock,
        market,
    )

    sector_strength = analyze_relative_strength(
        stock,
        sector,
    )

    high_proximity = calculate_high_proximity(
        stock,
        lookback=252,
    )

    acceleration = calculate_leadership_acceleration(
        market_strength
    )

    leader = calculate_emerging_leader_score(
        market_strength,
        sector_strength,
        high_proximity,
        acceleration,
    )

    # -------------------------
    # Opportunity State
    # -------------------------

    opportunity = analyze_opportunity_state(
        technical,
        leader,
    )

    # -------------------------
    # Risk Plan
    # -------------------------

    entry_price = float(
        stock["Close"].iloc[-1]
    )

    recent_swing_low = (
        entry_price - 5.0
    )

    atr = float(
        stock_with_indicators[
            "ATR14"
        ].iloc[-1]
    )

    trade_plan = calculate_trade_plan(
        capital=100000,
        risk_percent=0.5,
        entry_price=entry_price,
        recent_swing_low=recent_swing_low,
        atr=atr,
    )

    # -------------------------
    # Final Decision
    # -------------------------

    decision = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert trade_plan["status"] == "VALID"

    assert decision["decision"] in {
        "QUALIFIED",
        "WATCHLIST",
    }


def test_risk_veto_rejects_trade_even_if_setup_good():

    opportunity = {
        "opportunity": "HIGH",
        "conflict": False,
    }

    trade_plan = calculate_trade_plan(
        capital=100000,
        risk_percent=0.5,
        entry_price=500,
        recent_swing_low=420,
        atr=20,
        max_stop_percent=8.0,
    )

    decision = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert trade_plan["status"] == "REJECT"

    assert decision["decision"] == "REJECT"

    assert decision["reason"] == "RISK_REJECTED"

    assert decision["risk_reason"] == (
        "REJECT_TOO_WIDE"
    )


def test_low_opportunity_rejected_even_with_valid_risk():

    opportunity = {
        "opportunity": "LOW",
        "conflict": False,
    }

    trade_plan = calculate_trade_plan(
        capital=100000,
        risk_percent=0.5,
        entry_price=500,
        recent_swing_low=480,
        atr=10,
    )

    decision = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert trade_plan["status"] == "VALID"

    assert decision["decision"] == "REJECT"

    assert decision["reason"] == "LOW_OPPORTUNITY"


def test_conflict_rejected_even_with_valid_risk():

    opportunity = {
        "opportunity": "HIGH",
        "conflict": True,
    }

    trade_plan = calculate_trade_plan(
        capital=100000,
        risk_percent=0.5,
        entry_price=500,
        recent_swing_low=480,
        atr=10,
    )

    decision = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert trade_plan["status"] == "VALID"

    assert decision["decision"] == "REJECT"

    assert decision["reason"] == (
        "OPPORTUNITY_CONFLICT"
    )