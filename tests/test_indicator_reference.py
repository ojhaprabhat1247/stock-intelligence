import numpy as np
import pandas as pd

from ta.momentum import RSIIndicator
from ta.volatility import AverageTrueRange
from ta.trend import ADXIndicator

from ta.trend import ADXIndicator, MACD

from app.indicators.technical import (
    calculate_rsi,
    calculate_atr,
    calculate_adx,
    calculate_macd,
)


def make_reference_data(rows=300):
    values = []

    for i in range(rows):
        close = (
            100
            + (i * 0.03)
            + (np.sin(i / 5) * 2)
            + np.cos(i / 13)
        )

        open_price = close + (
            np.sin(i / 3) * 0.4
        )

        high = (
            max(open_price, close)
            + 1
            + abs(np.sin(i / 7)) * 0.5
        )

        low = (
            min(open_price, close)
            - 1
            - abs(np.cos(i / 9)) * 0.5
        )

        values.append({
            "Open": open_price,
            "High": high,
            "Low": low,
            "Close": close,
            "Volume": 100000 + (i * 100),
        })

    return pd.DataFrame(values)


def test_rsi_against_reference_library():
    data = make_reference_data()

    our_rsi = calculate_rsi(
        data,
        period=14
    )

    reference_rsi = RSIIndicator(
        close=data["Close"],
        window=14
    ).rsi()

    difference = abs(
        our_rsi.iloc[-1]
        - reference_rsi.iloc[-1]
    )

    assert difference < 0.25


def test_atr_against_reference_library():
    data = make_reference_data()

    our_atr = calculate_atr(
        data,
        period=14
    )

    reference_atr = AverageTrueRange(
        high=data["High"],
        low=data["Low"],
        close=data["Close"],
        window=14
    ).average_true_range()

    difference = abs(
        our_atr.iloc[-1]
        - reference_atr.iloc[-1]
    )

    assert difference < 0.25


def test_adx_against_reference_library():
    data = make_reference_data()

    our_adx, _, _ = calculate_adx(
        data,
        period=14
    )

    reference = ADXIndicator(
        high=data["High"],
        low=data["Low"],
        close=data["Close"],
        window=14
    )

    reference_adx = reference.adx()

    difference = abs(
        our_adx.iloc[-1]
        - reference_adx.iloc[-1]
    )

    assert difference < 0.50


def test_plus_di_against_reference_library():
    data = make_reference_data()

    _, our_plus_di, _ = calculate_adx(
        data,
        period=14
    )

    reference = ADXIndicator(
        high=data["High"],
        low=data["Low"],
        close=data["Close"],
        window=14
    )

    reference_plus_di = reference.adx_pos()

    difference = abs(
        our_plus_di.iloc[-1]
        - reference_plus_di.iloc[-1]
    )

    assert difference < 0.50


def test_minus_di_against_reference_library():
    data = make_reference_data()

    _, _, our_minus_di = calculate_adx(
        data,
        period=14
    )

    reference = ADXIndicator(
        high=data["High"],
        low=data["Low"],
        close=data["Close"],
        window=14
    )

    reference_minus_di = reference.adx_neg()

    difference = abs(
        our_minus_di.iloc[-1]
        - reference_minus_di.iloc[-1]
    )

    assert difference < 0.50
    
def test_macd_line_against_reference_library():
    data = make_reference_data()

    our_macd, _, _ = calculate_macd(data)

    reference = MACD(
        close=data["Close"],
        window_fast=12,
        window_slow=26,
        window_sign=9
    )

    reference_macd = reference.macd()

    difference = abs(
        our_macd.iloc[-1]
        - reference_macd.iloc[-1]
    )

    assert difference < 0.01


def test_macd_signal_against_reference_library():
    data = make_reference_data()

    _, our_signal, _ = calculate_macd(data)

    reference = MACD(
        close=data["Close"],
        window_fast=12,
        window_slow=26,
        window_sign=9
    )

    reference_signal = reference.macd_signal()

    difference = abs(
        our_signal.iloc[-1]
        - reference_signal.iloc[-1]
    )

    assert difference < 0.01


def test_macd_histogram_against_reference_library():
    data = make_reference_data()

    _, _, our_histogram = calculate_macd(data)

    reference = MACD(
        close=data["Close"],
        window_fast=12,
        window_slow=26,
        window_sign=9
    )

    reference_histogram = reference.macd_diff()

    difference = abs(
        our_histogram.iloc[-1]
        - reference_histogram.iloc[-1]
    )

    assert difference < 0.01