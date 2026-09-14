import numpy as np
import pandas as pd

from app.indicators.technical import add_basic_indicators
from app.analysis.technical_state import analyze_technical_state

from app.analysis.relative_strength import (
    analyze_relative_strength,
    calculate_high_proximity,
    calculate_leadership_acceleration,
    calculate_emerging_leader_score,
)

from app.analysis.opportunity_state import (
    analyze_opportunity_state,
)


def make_ohlcv_data(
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


def test_full_opportunity_pipeline():

    # Stronger stock
    stock = make_ohlcv_data(
        start=100,
        daily_trend=0.30,
    )

    # Slower market
    market = make_benchmark_data(
        start=100,
        daily_trend=0.05,
    )

    # Slower sector
    sector = make_benchmark_data(
        start=100,
        daily_trend=0.10,
    )

    # -------------------------
    # Technical pipeline
    # -------------------------

    stock_with_indicators = add_basic_indicators(
        stock
    )

    technical = analyze_technical_state(
        stock_with_indicators
    )

    # -------------------------
    # Relative strength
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
    # Final opportunity state
    # -------------------------

    opportunity = analyze_opportunity_state(
        technical,
        leader,
    )

    assert technical["bias"] in {
        "BULLISH",
        "NEUTRAL",
    }

    assert market_strength[
        "leadership"
    ] == "STRONG"

    assert sector_strength[
        "leadership"
    ] == "STRONG"

    assert leader["score"] >= 65

    assert opportunity["opportunity"] in {
        "HIGH",
        "MODERATE",
        "WATCHLIST",
    }

    assert opportunity["conflict"] is False


def test_pipeline_detects_weak_stock():

    stock = make_ohlcv_data(
        start=200,
        daily_trend=-0.20,
    )

    market = make_benchmark_data(
        start=100,
        daily_trend=0.15,
    )

    sector = make_benchmark_data(
        start=100,
        daily_trend=0.10,
    )

    stock_with_indicators = add_basic_indicators(
        stock
    )

    technical = analyze_technical_state(
        stock_with_indicators
    )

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
        252,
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

    opportunity = analyze_opportunity_state(
        technical,
        leader,
    )

    assert market_strength[
        "leadership"
    ] == "NONE"

    assert sector_strength[
        "leadership"
    ] == "NONE"

    assert leader[
        "classification"
    ] in {
        "WEAK",
        "WATCHLIST",
    }

    assert opportunity["opportunity"] in {
        "LOW",
        "REJECT",
    }