import numpy as np
import pandas as pd

from app.indicators.technical import add_basic_indicators
from app.analysis.technical_state import analyze_technical_state


def make_bullish_market_data():
    rows = 306
    i = np.arange(rows)

    close = (
        100
        + (i * 0.20)
        + (4 * np.sin(2 * np.pi * i / 20))
    )

    open_price = close - 0.30

    high = close + 1.00
    low = close - 1.00

    volume = (
        100000
        + (i * 100)
    )

    return pd.DataFrame({
        "Open": open_price,
        "High": high,
        "Low": low,
        "Close": close,
        "Volume": volume,
    })


def make_bearish_market_data():
    rows = 316
    i = np.arange(rows)

    close = (
        200
        - (i * 0.20)
        + (4 * np.sin(2 * np.pi * i / 20))
    )

    open_price = close + 0.30

    high = close + 1.00
    low = close - 1.00

    volume = (
        100000
        + (i * 100)
    )

    return pd.DataFrame({
        "Open": open_price,
        "High": high,
        "Low": low,
        "Close": close,
        "Volume": volume,
    })


def test_full_bullish_pipeline():
    raw_data = make_bullish_market_data()

    data = add_basic_indicators(
        raw_data
    )

    result = analyze_technical_state(
        data
    )

    assert result["trend"] in {
        "BULLISH",
        "STRONG_BULLISH",
    }

    assert result["slope_alignment"] == "RISING"

    assert result["structure"] == "BULLISH"

    assert result["bias"] == "BULLISH"

    assert result["bullish_points"] > result["bearish_points"]


def test_full_bearish_pipeline():
    raw_data = make_bearish_market_data()

    data = add_basic_indicators(
        raw_data
    )

    result = analyze_technical_state(
        data
    )

    assert result["trend"] in {
        "BEARISH",
        "STRONG_BEARISH",
    }

    assert result["slope_alignment"] == "FALLING"

    assert result["structure"] == "BEARISH"

    assert result["bias"] == "BEARISH"

    assert result["bearish_points"] > result["bullish_points"]


def test_pipeline_creates_required_indicators():
    raw_data = make_bullish_market_data()

    data = add_basic_indicators(
        raw_data
    )

    required = [
        "EMA20",
        "EMA50",
        "EMA200",
        "RSI14",
        "ATR14",
        "MACD",
        "MACDSignal",
        "MACDHistogram",
        "ADX14",
        "PlusDI14",
        "MinusDI14",
    ]

    for column in required:
        assert column in data.columns


def test_pipeline_has_no_invalid_latest_values():
    raw_data = make_bullish_market_data()

    data = add_basic_indicators(
        raw_data
    )

    latest = data.iloc[-1]

    columns = [
        "EMA20",
        "EMA50",
        "EMA200",
        "RSI14",
        "ATR14",
        "MACD",
        "MACDSignal",
        "MACDHistogram",
        "ADX14",
        "PlusDI14",
        "MinusDI14",
    ]

    assert latest[columns].notna().all()