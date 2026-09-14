import numpy as np
import pandas as pd

from app.analysis.multi_stock_scanner import (
    scan_multiple_stocks,
)


def make_stock_data(
    start: float = 100.0,
    daily_trend: float = 0.30,
    rows: int = 320,
) -> pd.DataFrame:

    i = np.arange(rows)

    close = (
        start
        + (i * daily_trend)
        + (4 * np.sin(
            2 * np.pi * i / 20
        ))
    )

    return pd.DataFrame({
        "Open": close - 0.30,
        "High": close + 1.20,
        "Low": close - 1.20,
        "Close": close,
        "Volume": (
            100000
            + (i * 250)
        ),
    })


def make_benchmark_data(
    start: float = 100.0,
    daily_trend: float = 0.05,
    rows: int = 320,
) -> pd.DataFrame:

    i = np.arange(rows)

    close = (
        start
        + (i * daily_trend)
    )

    return pd.DataFrame({
        "Close": close,
    })


def test_multi_stock_scan_counts_are_correct():

    market = make_benchmark_data(
        daily_trend=0.05
    )

    sector = make_benchmark_data(
        daily_trend=0.10
    )

    stocks = [
        {
            "symbol": "AAA",
            "stock_data": make_stock_data(
                daily_trend=0.35
            ),
            "sector_data": sector,
        },
        {
            "symbol": "BBB",
            "stock_data": make_stock_data(
                daily_trend=0.20
            ),
            "sector_data": sector,
        },
    ]

    result = scan_multiple_stocks(
        stocks=stocks,
        market_data=market,
        capital=100000,
        risk_percent=0.5,
    )

    assert result[
        "total_count"
    ] == 2

    assert result[
        "analyzed_count"
    ] == 2

    assert result[
        "blocked_count"
    ] == 0

    assert (
        result[
            "qualified_count"
        ]
        + result[
            "watchlist_count"
        ]
        + result[
            "rejected_count"
        ]
    ) == 2


def test_missing_symbol_is_blocked():

    market = make_benchmark_data()
    sector = make_benchmark_data()

    stocks = [
        {
            "symbol": "",
            "stock_data": (
                make_stock_data()
            ),
            "sector_data": sector,
        }
    ]

    result = scan_multiple_stocks(
        stocks=stocks,
        market_data=market,
        capital=100000,
        risk_percent=0.5,
    )

    assert result[
        "blocked_count"
    ] == 1

    assert result[
        "analyzed_count"
    ] == 0

    assert result[
        "blocked"
    ][0]["reason"] == (
        "MISSING_SYMBOL"
    )


def test_missing_stock_data_is_blocked():

    market = make_benchmark_data()
    sector = make_benchmark_data()

    stocks = [
        {
            "symbol": "AAA",
            "stock_data": None,
            "sector_data": sector,
        }
    ]

    result = scan_multiple_stocks(
        stocks=stocks,
        market_data=market,
        capital=100000,
        risk_percent=0.5,
    )

    assert result[
        "blocked_count"
    ] == 1

    assert result[
        "blocked"
    ][0]["reason"] == (
        "MISSING_STOCK_DATA"
    )


def test_missing_sector_data_is_blocked():

    market = make_benchmark_data()

    stocks = [
        {
            "symbol": "AAA",
            "stock_data": (
                make_stock_data()
            ),
            "sector_data": None,
        }
    ]

    result = scan_multiple_stocks(
        stocks=stocks,
        market_data=market,
        capital=100000,
        risk_percent=0.5,
    )

    assert result[
        "blocked_count"
    ] == 1

    assert result[
        "blocked"
    ][0]["reason"] == (
        "MISSING_SECTOR_DATA"
    )


def test_one_bad_stock_does_not_crash_scan():

    market = make_benchmark_data()
    sector = make_benchmark_data()

    bad_stock = pd.DataFrame({
        "Close": [100, 101, 102],
    })

    stocks = [
        {
            "symbol": "GOOD",
            "stock_data": (
                make_stock_data()
            ),
            "sector_data": sector,
        },
        {
            "symbol": "BAD",
            "stock_data": bad_stock,
            "sector_data": sector,
        },
    ]

    result = scan_multiple_stocks(
        stocks=stocks,
        market_data=market,
        capital=100000,
        risk_percent=0.5,
    )

    assert result[
        "total_count"
    ] == 2

    assert result[
        "analyzed_count"
    ] == 1

    assert result[
        "blocked_count"
    ] == 1

    assert result[
        "blocked"
    ][0]["symbol"] == "BAD"

    assert result[
        "blocked"
    ][0]["reason"] == (
        "ANALYSIS_ERROR"
    )


def test_invalid_stocks_type_raises_error():

    try:
        scan_multiple_stocks(
            stocks="AAA",
            market_data=(
                make_benchmark_data()
            ),
            capital=100000,
            risk_percent=0.5,
        )

        assert False

    except ValueError:
        assert True