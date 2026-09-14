import pandas as pd
import pytest

from app.analysis.market_structure import (
    find_swing_highs,
    find_swing_lows,
    compare_swing_levels,
    classify_market_structure,
)


def make_structure_data():
    index = pd.date_range(
        "2026-01-01",
        periods=15,
        freq="D"
    )

    return pd.DataFrame(
        {
            "High": [
                10, 11, 12, 15, 12,
                11, 13, 17, 13, 12,
                14, 19, 14, 13, 12
            ],
            "Low": [
                8, 9, 10, 11, 9,
                7, 10, 12, 10, 8,
                11, 14, 11, 10, 9
            ],
            "ATR14": [2.0] * 15,
        },
        index=index
    )


def test_find_swing_highs():
    data = make_structure_data()

    swings = find_swing_highs(
        data,
        window=1
    )

    assert len(swings) > 0

    prices = [
        swing["price"]
        for swing in swings
    ]

    assert 15.0 in prices
    assert 17.0 in prices
    assert 19.0 in prices


def test_find_swing_lows():
    data = make_structure_data()

    swings = find_swing_lows(
        data,
        window=1
    )

    assert len(swings) > 0

    prices = [
        swing["price"]
        for swing in swings
    ]

    assert 7.0 in prices
    assert 8.0 in prices


def test_compare_higher_level():
    result = compare_swing_levels(
        new_price=110,
        old_price=100,
        atr=10
    )

    assert result == "HIGHER"


def test_compare_lower_level():
    result = compare_swing_levels(
        new_price=90,
        old_price=100,
        atr=10
    )

    assert result == "LOWER"


def test_compare_equal_with_atr_tolerance():
    result = compare_swing_levels(
        new_price=101,
        old_price=100,
        atr=10
    )

    assert result == "EQUAL"


def test_invalid_atr_raises_error():
    with pytest.raises(ValueError):
        compare_swing_levels(
            new_price=110,
            old_price=100,
            atr=0
        )


def test_empty_data_raises_error():
    with pytest.raises(ValueError):
        classify_market_structure(
            pd.DataFrame()
        )


def test_missing_atr_raises_error():
    data = pd.DataFrame({
        "High": [10, 12, 10],
        "Low": [8, 9, 8]
    })

    with pytest.raises(ValueError):
        classify_market_structure(data)