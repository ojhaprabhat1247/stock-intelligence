import pandas as pd
import pytest

from app.analysis.trend_strength import (
    analyze_trend_strength
)


def make_data(adx, plus_di, minus_di):
    return pd.DataFrame({
        "ADX14": [adx],
        "PlusDI14": [plus_di],
        "MinusDI14": [minus_di],
    })


def test_bullish_direction():
    result = analyze_trend_strength(
        make_data(30, 35, 15)
    )

    assert result["direction"] == "BULLISH"
    assert result["strength"] == "STRONG"


def test_bearish_direction():
    result = analyze_trend_strength(
        make_data(30, 15, 35)
    )

    assert result["direction"] == "BEARISH"
    assert result["strength"] == "STRONG"


def test_neutral_direction():
    result = analyze_trend_strength(
        make_data(15, 20, 20)
    )

    assert result["direction"] == "NEUTRAL"


def test_weak_strength():
    result = analyze_trend_strength(
        make_data(15, 30, 10)
    )

    assert result["strength"] == "WEAK"


def test_moderate_strength():
    result = analyze_trend_strength(
        make_data(22, 30, 10)
    )

    assert result["strength"] == "MODERATE"


def test_very_strong_strength():
    result = analyze_trend_strength(
        make_data(45, 40, 10)
    )

    assert result["strength"] == "VERY_STRONG"


def test_empty_data_raises_error():
    with pytest.raises(ValueError):
        analyze_trend_strength(
            pd.DataFrame()
        )


def test_missing_columns_raises_error():
    data = pd.DataFrame({
        "ADX14": [30]
    })

    with pytest.raises(ValueError):
        analyze_trend_strength(data)


def test_nan_value_raises_error():
    data = make_data(
        float("nan"),
        30,
        10
    )

    with pytest.raises(ValueError):
        analyze_trend_strength(data)