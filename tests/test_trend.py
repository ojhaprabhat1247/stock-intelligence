import pandas as pd

from app.analysis.trend import (
    calculate_ema_slope,
    classify_trend
)


def make_bullish_data():
    return pd.DataFrame({
        "Close": [100, 102, 104, 106, 108, 110],
        "EMA20": [95, 97, 99, 101, 103, 105],
        "EMA50": [90, 91, 92, 93, 94, 95],
        "EMA200": [80, 81, 82, 83, 84, 85],
    })


def test_ema_slope_positive():
    data = make_bullish_data()

    slope = calculate_ema_slope(
        data,
        "EMA20",
        lookback=2
    )

    assert slope > 0


def test_classify_strong_bullish():
    data = make_bullish_data()

    result = classify_trend(data)

    assert result["trend"] == "STRONG_BULLISH"
    assert result["slope_alignment"] == "RISING"


def test_empty_data_raises_error():
    data = pd.DataFrame()

    try:
        classify_trend(data)
        assert False
    except ValueError:
        assert True
        
        
def make_bearish_data():
    return pd.DataFrame({
        "Close": [110, 108, 106, 104, 102, 100],
        "EMA20": [115, 113, 111, 109, 107, 105],
        "EMA50": [120, 119, 118, 117, 116, 115],
        "EMA200": [130, 129, 128, 127, 126, 125],
    })


def test_classify_strong_bearish():
    data = make_bearish_data()

    result = classify_trend(data)

    assert result["trend"] == "STRONG_BEARISH"
    assert result["slope_alignment"] == "FALLING"


def test_missing_columns_raises_error():
    data = pd.DataFrame({
        "Close": [100, 101, 102]
    })

    try:
        classify_trend(data)
        assert False
    except ValueError:
        assert True


def test_insufficient_data_for_slope():
    data = pd.DataFrame({
        "EMA20": [100, 101]
    })

    try:
        calculate_ema_slope(
            data,
            "EMA20",
            lookback=5
        )
        assert False
    except ValueError:
        assert True


def test_zero_previous_ema_raises_error():
    data = pd.DataFrame({
        "EMA20": [0, 10, 20, 30, 40, 50]
    })

    try:
        calculate_ema_slope(
            data,
            "EMA20",
            lookback=5
        )
        assert False
    except ValueError:
        assert True