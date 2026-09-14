import numpy as np
import pandas as pd
import pytest

from app.analysis.scan_pipeline import (
    build_scan_record,
)


def make_stock_data(
    start: float = 100.0,
    daily_trend: float = 0.35,
    rows: int = 320,
) -> pd.DataFrame:

    i = np.arange(rows)

    close = (
        start
        + (i * daily_trend)
        + (4 * np.sin(2 * np.pi * i / 20))
    )

    return pd.DataFrame({
        "Open": close - 0.30,
        "High": close + 1.20,
        "Low": close - 1.20,
        "Close": close,
        "Volume": 100000 + (i * 250),
    })


def make_benchmark_data(
    start: float,
    daily_trend: float,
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


def test_build_scan_record_returns_complete_result():

    stock = make_stock_data(
        start=100,
        daily_trend=0.35,
    )

    market = make_benchmark_data(
        start=100,
        daily_trend=0.05,
    )

    sector = make_benchmark_data(
        start=100,
        daily_trend=0.10,
    )

    result = build_scan_record(
        symbol="AAA",
        stock_data=stock,
        market_data=market,
        sector_data=sector,
        capital=100000,
        risk_percent=0.5,
    )

    assert result["symbol"] == "AAA"

    assert result["decision"] in {
        "QUALIFIED",
        "WATCHLIST",
        "REJECT",
    }

    assert result[
        "ranking_classification"
    ] in {
        "TOP_TIER",
        "STRONG",
        "WATCHLIST",
        "LOW",
        "REJECT",
    }

    assert 0 <= result[
        "ranking_score"
    ] <= 100

    assert "technical" in result
    assert "leader" in result
    assert "opportunity" in result
    assert "trade_plan" in result
    assert "ranking" in result

    assert "market_rs" in result
    assert "sector_rs" in result

    assert "reference_price" in result
    assert "reference_price_source" in result
    assert "market_session" in result
    assert "last_close" in result


def test_symbol_is_normalized():

    stock = make_stock_data()

    market = make_benchmark_data(
        100,
        0.05,
    )

    sector = make_benchmark_data(
        100,
        0.10,
    )

    result = build_scan_record(
        symbol="  aaa  ",
        stock_data=stock,
        market_data=market,
        sector_data=sector,
        capital=100000,
        risk_percent=0.5,
    )

    assert result["symbol"] == "AAA"


def test_empty_symbol_raises_error():

    stock = make_stock_data()

    market = make_benchmark_data(
        100,
        0.05,
    )

    sector = make_benchmark_data(
        100,
        0.10,
    )

    with pytest.raises(ValueError):

        build_scan_record(
            symbol="",
            stock_data=stock,
            market_data=market,
            sector_data=sector,
            capital=100000,
            risk_percent=0.5,
        )


def test_risk_budget_is_respected_when_trade_valid():

    stock = make_stock_data(
        daily_trend=0.35,
    )

    market = make_benchmark_data(
        100,
        0.05,
    )

    sector = make_benchmark_data(
        100,
        0.10,
    )

    result = build_scan_record(
        symbol="AAA",
        stock_data=stock,
        market_data=market,
        sector_data=sector,
        capital=100000,
        risk_percent=0.5,
    )

    trade_plan = result[
        "trade_plan"
    ]

    if trade_plan["status"] == "VALID":

        assert trade_plan[
            "actual_risk"
        ] <= 500

        assert trade_plan[
            "quantity"
        ] > 0


def test_scan_record_preserves_risk_veto():

    stock = make_stock_data(
        start=100,
        daily_trend=0.01,
    )

    market = make_benchmark_data(
        100,
        0.005,
    )

    sector = make_benchmark_data(
        100,
        0.006,
    )

    result = build_scan_record(
        symbol="RISK",
        stock_data=stock,
        market_data=market,
        sector_data=sector,
        capital=100000,
        risk_percent=0.5,
    )

    if result[
        "trade_plan"
    ]["status"] == "REJECT":

        assert result[
            "decision"
        ] == "REJECT"

        assert result[
            "ranking_score"
        ] == 0.0


def test_closed_market_uses_last_close():

    stock = make_stock_data()

    market = make_benchmark_data(
        100,
        0.05,
    )

    sector = make_benchmark_data(
        100,
        0.10,
    )

    expected_close = float(
        stock["Close"].iloc[-1]
    )

    result = build_scan_record(
        symbol="AAA",
        stock_data=stock,
        market_data=market,
        sector_data=sector,
        capital=100000,
        risk_percent=0.5,
        market_session="CLOSED",
    )

    assert result[
        "reference_price"
    ] == expected_close

    assert result[
        "reference_price_source"
    ] == "LAST_CLOSE"

    assert result[
        "market_session"
    ] == "CLOSED"

    assert result[
        "last_close"
    ] == expected_close

    assert result[
        "trade_plan"
    ]["entry_price"] == expected_close


def test_open_market_uses_live_price():

    stock = make_stock_data()

    market = make_benchmark_data(
        100,
        0.05,
    )

    sector = make_benchmark_data(
        100,
        0.10,
    )

    live_price = 250.0

    result = build_scan_record(
        symbol="AAA",
        stock_data=stock,
        market_data=market,
        sector_data=sector,
        capital=100000,
        risk_percent=0.5,
        market_session="OPEN",
        live_price=live_price,
    )

    assert result[
        "reference_price"
    ] == live_price

    assert result[
        "reference_price_source"
    ] == "LIVE_PRICE"

    assert result[
        "market_session"
    ] == "OPEN"

    assert result[
        "last_close"
    ] == float(
        stock["Close"].iloc[-1]
    )

    assert result[
        "trade_plan"
    ]["entry_price"] == live_price


def test_open_market_without_live_price_raises_error():

    stock = make_stock_data()

    market = make_benchmark_data(
        100,
        0.05,
    )

    sector = make_benchmark_data(
        100,
        0.10,
    )

    with pytest.raises(
        ValueError,
        match="Live price is required",
    ):

        build_scan_record(
            symbol="AAA",
            stock_data=stock,
            market_data=market,
            sector_data=sector,
            capital=100000,
            risk_percent=0.5,
            market_session="OPEN",
            live_price=None,
        )