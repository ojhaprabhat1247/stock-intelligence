import pandas as pd
import pytest

import app.analysis.technical_state as technical_state


def make_base_data(
    rsi=65,
    macd=2,
    macd_signal=1,
    macd_histogram=1,
):
    return pd.DataFrame({
        "Close": [100],
        "EMA20": [95],
        "EMA50": [90],
        "EMA200": [80],
        "RSI14": [rsi],
        "MACD": [macd],
        "MACDSignal": [macd_signal],
        "MACDHistogram": [macd_histogram],
        "ATR14": [2],
        "ADX14": [30],
        "PlusDI14": [25],
        "MinusDI14": [15],
    })


def bullish_structure():
    return {
        "structure": "BULLISH",
        "high_structure": "HH",
        "low_structure": "HL",

        "previous_high": {
            "index": 10,
            "date": None,
            "price": 105.0,
        },

        "latest_high": {
            "index": 20,
            "date": None,
            "price": 110.0,
        },

        "previous_low": {
            "index": 12,
            "date": None,
            "price": 95.0,
        },

        "latest_low": {
            "index": 22,
            "date": None,
            "price": 100.0,
        },
    }


def bearish_structure():
    return {
        "structure": "BEARISH",
        "high_structure": "LH",
        "low_structure": "LL",

        "previous_high": {
            "index": 10,
            "date": None,
            "price": 110.0,
        },

        "latest_high": {
            "index": 20,
            "date": None,
            "price": 105.0,
        },

        "previous_low": {
            "index": 12,
            "date": None,
            "price": 100.0,
        },

        "latest_low": {
            "index": 22,
            "date": None,
            "price": 95.0,
        },
    }


def mixed_structure():
    return {
        "structure": "MIXED",
        "high_structure": "HH",
        "low_structure": "LL",

        "previous_high": {
            "index": 10,
            "date": None,
            "price": 105.0,
        },

        "latest_high": {
            "index": 20,
            "date": None,
            "price": 110.0,
        },

        "previous_low": {
            "index": 12,
            "date": None,
            "price": 100.0,
        },

        "latest_low": {
            "index": 22,
            "date": None,
            "price": 95.0,
        },
    }


def test_strong_bullish_state(
    monkeypatch
):

    monkeypatch.setattr(
        technical_state,
        "classify_trend",
        lambda data: {
            "trend": "STRONG_BULLISH",
            "slope_alignment": "RISING",
        },
    )

    monkeypatch.setattr(
        technical_state,
        "classify_market_structure",
        lambda data: bullish_structure(),
    )

    monkeypatch.setattr(
        technical_state,
        "analyze_trend_strength",
        lambda data: {
            "direction": "BULLISH",
            "strength": "STRONG",
        },
    )

    data = make_base_data(
        rsi=65,
        macd=2,
        macd_signal=1,
        macd_histogram=1,
    )

    result = (
        technical_state
        .analyze_technical_state(
            data
        )
    )

    assert result["bias"] == "BULLISH"
    assert result["quality"] == "STRONG"

    assert result[
        "bullish_points"
    ] == 7

    assert result[
        "bearish_points"
    ] == 0

    assert result[
        "macd_direction"
    ] == "BULLISH"

    assert result[
        "rsi_state"
    ] == "BULLISH"

    assert result[
        "latest_low"
    ]["price"] == 100.0


def test_strong_bearish_state(
    monkeypatch
):

    monkeypatch.setattr(
        technical_state,
        "classify_trend",
        lambda data: {
            "trend": "STRONG_BEARISH",
            "slope_alignment": "FALLING",
        },
    )

    monkeypatch.setattr(
        technical_state,
        "classify_market_structure",
        lambda data: bearish_structure(),
    )

    monkeypatch.setattr(
        technical_state,
        "analyze_trend_strength",
        lambda data: {
            "direction": "BEARISH",
            "strength": "STRONG",
        },
    )

    data = pd.DataFrame({
        "Close": [100],
        "EMA20": [105],
        "EMA50": [110],
        "EMA200": [120],
        "RSI14": [35],
        "MACD": [-2],
        "MACDSignal": [-1],
        "MACDHistogram": [-1],
        "ATR14": [2],
        "ADX14": [30],
        "PlusDI14": [15],
        "MinusDI14": [25],
    })

    result = (
        technical_state
        .analyze_technical_state(
            data
        )
    )

    assert result["bias"] == "BEARISH"
    assert result["quality"] == "STRONG"

    assert result[
        "bearish_points"
    ] == 7

    assert result[
        "bullish_points"
    ] == 0

    assert result[
        "macd_direction"
    ] == "BEARISH"

    assert result[
        "rsi_state"
    ] == "BEARISH"

    assert result[
        "latest_low"
    ]["price"] == 95.0


def test_conflicting_state_becomes_neutral(
    monkeypatch
):

    monkeypatch.setattr(
        technical_state,
        "classify_trend",
        lambda data: {
            "trend": "STRONG_BULLISH",
            "slope_alignment": "RISING",
        },
    )

    monkeypatch.setattr(
        technical_state,
        "classify_market_structure",
        lambda data: bearish_structure(),
    )

    monkeypatch.setattr(
        technical_state,
        "analyze_trend_strength",
        lambda data: {
            "direction": "BEARISH",
            "strength": "STRONG",
        },
    )

    data = make_base_data(
        rsi=50,
        macd=1,
        macd_signal=1,
        macd_histogram=0,
    )

    result = (
        technical_state
        .analyze_technical_state(
            data
        )
    )

    assert result["bias"] == "NEUTRAL"
    assert result["quality"] == "WEAK"


def test_moderate_quality(
    monkeypatch
):

    monkeypatch.setattr(
        technical_state,
        "classify_trend",
        lambda data: {
            "trend": "STRONG_BULLISH",
            "slope_alignment": "RISING",
        },
    )

    monkeypatch.setattr(
        technical_state,
        "classify_market_structure",
        lambda data: bullish_structure(),
    )

    monkeypatch.setattr(
        technical_state,
        "analyze_trend_strength",
        lambda data: {
            "direction": "BULLISH",
            "strength": "WEAK",
        },
    )

    data = make_base_data(
        rsi=65,
        macd=2,
        macd_signal=1,
        macd_histogram=1,
    )

    result = (
        technical_state
        .analyze_technical_state(
            data
        )
    )

    assert result["bias"] == "BULLISH"

    assert result[
        "quality"
    ] == "MODERATE"


def test_missing_required_column_raises_error():

    data = pd.DataFrame({
        "Close": [100],
        "EMA20": [95],
        "EMA50": [90],
        "EMA200": [80],
        "RSI14": [65],
        "MACD": [2],
        "MACDSignal": [1],
        "ATR14": [2],
        "ADX14": [30],
        "PlusDI14": [25],
        "MinusDI14": [15],
    })

    with pytest.raises(
        ValueError
    ):
        technical_state.analyze_technical_state(
            data
        )


def test_empty_data_raises_error():

    data = pd.DataFrame()

    with pytest.raises(
        ValueError
    ):
        technical_state.analyze_technical_state(
            data
        )


def test_bullish_bias_with_opposite_structure_is_not_strong(
    monkeypatch
):

    monkeypatch.setattr(
        technical_state,
        "classify_trend",
        lambda data: {
            "trend": "STRONG_BULLISH",
            "slope_alignment": "RISING",
        },
    )

    monkeypatch.setattr(
        technical_state,
        "classify_market_structure",
        lambda data: bearish_structure(),
    )

    monkeypatch.setattr(
        technical_state,
        "analyze_trend_strength",
        lambda data: {
            "direction": "BULLISH",
            "strength": "STRONG",
        },
    )

    data = pd.DataFrame({
        "Close": [100],
        "EMA20": [95],
        "EMA50": [90],
        "EMA200": [80],
        "RSI14": [65],
        "MACD": [2],
        "MACDSignal": [1],
        "MACDHistogram": [1],
        "ATR14": [2],
        "ADX14": [30],
        "PlusDI14": [25],
        "MinusDI14": [15],
    })

    result = (
        technical_state
        .analyze_technical_state(
            data
        )
    )

    assert result["bias"] == "BULLISH"

    assert result[
        "quality"
    ] == "MODERATE"


def test_bearish_bias_with_opposite_structure_is_not_strong(
    monkeypatch
):

    monkeypatch.setattr(
        technical_state,
        "classify_trend",
        lambda data: {
            "trend": "STRONG_BEARISH",
            "slope_alignment": "FALLING",
        },
    )

    monkeypatch.setattr(
        technical_state,
        "classify_market_structure",
        lambda data: bullish_structure(),
    )

    monkeypatch.setattr(
        technical_state,
        "analyze_trend_strength",
        lambda data: {
            "direction": "BEARISH",
            "strength": "STRONG",
        },
    )

    data = pd.DataFrame({
        "Close": [100],
        "EMA20": [105],
        "EMA50": [110],
        "EMA200": [120],
        "RSI14": [35],
        "MACD": [-2],
        "MACDSignal": [-1],
        "MACDHistogram": [-1],
        "ATR14": [2],
        "ADX14": [30],
        "PlusDI14": [15],
        "MinusDI14": [25],
    })

    result = (
        technical_state
        .analyze_technical_state(
            data
        )
    )

    assert result["bias"] == "BEARISH"

    assert result[
        "quality"
    ] == "MODERATE"