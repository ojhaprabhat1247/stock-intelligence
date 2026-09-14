import pandas as pd
import pytest

from app.indicators.technical import (
    calculate_ema,
    calculate_rsi,
    calculate_atr,
    calculate_adx,
    add_basic_indicators,
    calculate_macd,
)


def make_uptrend_data(rows=250):
    close = [100 + i for i in range(rows)]

    return pd.DataFrame({
        "Open": [price - 0.5 for price in close],
        "High": [price + 1 for price in close],
        "Low": [price - 1 for price in close],
        "Close": close,
        "Volume": [1000 + (i * 10) for i in range(rows)],
    })


def test_ema_length_matches_data():
    data = make_uptrend_data()

    ema = calculate_ema(data, 20)

    assert len(ema) == len(data)


def test_ema_rises_in_uptrend():
    data = make_uptrend_data()

    ema = calculate_ema(data, 20)

    assert ema.iloc[-1] > ema.iloc[-20]


def test_rsi_high_in_continuous_uptrend():
    data = make_uptrend_data()

    rsi = calculate_rsi(data, 14)

    assert rsi.iloc[-1] > 70
    assert rsi.iloc[-1] <= 100


def test_atr_positive():
    data = make_uptrend_data()

    atr = calculate_atr(data, 14)

    assert atr.iloc[-1] > 0


def test_atr_known_constant_range():
    rows = 40

    data = pd.DataFrame({
        "High": [101.0] * rows,
        "Low": [99.0] * rows,
        "Close": [100.0] * rows,
    })

    atr = calculate_atr(data, 14)

    assert atr.iloc[-1] == pytest.approx(
        2.0,
        rel=1e-6
    )


def test_adx_output_lengths():
    data = make_uptrend_data()

    adx, plus_di, minus_di = calculate_adx(
        data,
        14
    )

    assert len(adx) == len(data)
    assert len(plus_di) == len(data)
    assert len(minus_di) == len(data)


def test_plus_di_greater_in_clean_uptrend():
    data = make_uptrend_data()

    adx, plus_di, minus_di = calculate_adx(
        data,
        14
    )

    assert plus_di.iloc[-1] > minus_di.iloc[-1]


def test_adx_is_valid_percentage():
    data = make_uptrend_data()

    adx, _, _ = calculate_adx(
        data,
        14
    )

    latest_adx = adx.iloc[-1]

    assert pd.notna(latest_adx)
    assert 0 <= latest_adx <= 100


def test_add_basic_indicators_columns():
    data = make_uptrend_data()

    result = add_basic_indicators(data)

    expected_columns = [
        "EMA20",
        "EMA50",
        "EMA200",
        "RSI14",
        "ATR14",
        "VolumeAvg20",
        "VolumeRatio",
        "ADX14",
        "PlusDI14",
        "MinusDI14",
        "MACD",
        "MACDSignal",
        "MACDHistogram",
    ]

    for column in expected_columns:
        assert column in result.columns


def test_volume_ratio_calculation():
    rows = 250

    data = pd.DataFrame({
        "Open": [100.0] * rows,
        "High": [101.0] * rows,
        "Low": [99.0] * rows,
        "Close": [100.0] * rows,
        "Volume": [1000.0] * rows,
    })

    result = add_basic_indicators(data)

    assert result["VolumeRatio"].iloc[-1] == pytest.approx(
        1.0,
        rel=1e-6
    )
    
def test_macd_output_lengths():
    data = make_uptrend_data()

    macd, signal, histogram = calculate_macd(data)

    assert len(macd) == len(data)
    assert len(signal) == len(data)
    assert len(histogram) == len(data)


def test_macd_histogram_identity():
    data = make_uptrend_data()

    macd, signal, histogram = calculate_macd(data)

    expected = macd.iloc[-1] - signal.iloc[-1]

    assert histogram.iloc[-1] == pytest.approx(
        expected,
        rel=1e-9
    )


def test_macd_positive_in_clean_uptrend():
    data = make_uptrend_data()

    macd, _, _ = calculate_macd(data)

    assert macd.iloc[-1] > 0