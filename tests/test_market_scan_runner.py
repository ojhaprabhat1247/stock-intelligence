import pandas as pd

import app.analysis.market_scan_runner as runner


def make_data(
    rows: int = 252,
) -> pd.DataFrame:

    return pd.DataFrame({
        "Open": [100.0] * rows,
        "High": [102.0] * rows,
        "Low": [99.0] * rows,
        "Close": [101.0] * rows,
        "Volume": [100000] * rows,
    })


def test_run_market_scan_success(
    monkeypatch,
):

    fake_data = make_data()

    monkeypatch.setattr(
        runner,
        "build_multi_stock_scan_inputs",
        lambda **kwargs: {
            "ready": [
                {
                    "symbol": "AAA",
                    "stock_data": fake_data,
                    "market_data": fake_data,
                    "sector_data": fake_data,
                },
                {
                    "symbol": "BBB",
                    "stock_data": fake_data,
                    "market_data": fake_data,
                    "sector_data": fake_data,
                },
            ],
            "blocked": [],
            "ready_count": 2,
            "blocked_count": 0,
            "total_count": 2,
        },
    )

    monkeypatch.setattr(
        runner,
        "scan_multiple_stocks",
        lambda **kwargs: {
            "qualified": [
                {
                    "symbol": "AAA",
                    "decision": "QUALIFIED",
                }
            ],
            "watchlist": [
                {
                    "symbol": "BBB",
                    "decision": "WATCHLIST",
                }
            ],
            "rejected": [],
            "blocked": [],
            "qualified_count": 1,
            "watchlist_count": 1,
            "rejected_count": 0,
            "blocked_count": 0,
            "analyzed_count": 2,
            "total_count": 2,
        },
    )

    result = runner.run_market_scan(
        symbols=[
            "AAA",
            "BBB",
        ],
        capital=100000,
        risk_percent=0.5,
    )

    assert result[
        "qualified_count"
    ] == 1

    assert result[
        "watchlist_count"
    ] == 1

    assert result[
        "rejected_count"
    ] == 0

    assert result[
        "blocked_count"
    ] == 0

    assert result[
        "analyzed_count"
    ] == 2

    assert result[
        "total_count"
    ] == 2


def test_builder_blocked_is_preserved(
    monkeypatch,
):

    fake_data = make_data()

    monkeypatch.setattr(
        runner,
        "build_multi_stock_scan_inputs",
        lambda **kwargs: {
            "ready": [
                {
                    "symbol": "AAA",
                    "stock_data": fake_data,
                    "market_data": fake_data,
                    "sector_data": fake_data,
                }
            ],
            "blocked": [
                {
                    "symbol": "BAD",
                    "status": "BLOCKED",
                    "reason": "DATA_BUILD_ERROR",
                }
            ],
            "ready_count": 1,
            "blocked_count": 1,
            "total_count": 2,
        },
    )

    monkeypatch.setattr(
        runner,
        "scan_multiple_stocks",
        lambda **kwargs: {
            "qualified": [],
            "watchlist": [],
            "rejected": [
                {
                    "symbol": "AAA",
                    "decision": "REJECT",
                }
            ],
            "blocked": [],
            "qualified_count": 0,
            "watchlist_count": 0,
            "rejected_count": 1,
            "blocked_count": 0,
            "analyzed_count": 1,
            "total_count": 1,
        },
    )

    result = runner.run_market_scan(
        symbols=[
            "AAA",
            "BAD",
        ],
        capital=100000,
        risk_percent=0.5,
    )

    assert result[
        "blocked_count"
    ] == 1

    assert result[
        "blocked"
    ][0]["symbol"] == "BAD"

    assert result[
        "blocked"
    ][0]["reason"] == (
        "DATA_BUILD_ERROR"
    )

    assert result[
        "rejected_count"
    ] == 1

    assert result[
        "analyzed_count"
    ] == 1

    assert result[
        "total_count"
    ] == 2


def test_analysis_blocked_is_preserved(
    monkeypatch,
):

    fake_data = make_data()

    monkeypatch.setattr(
        runner,
        "build_multi_stock_scan_inputs",
        lambda **kwargs: {
            "ready": [
                {
                    "symbol": "AAA",
                    "stock_data": fake_data,
                    "market_data": fake_data,
                    "sector_data": fake_data,
                }
            ],
            "blocked": [],
            "ready_count": 1,
            "blocked_count": 0,
            "total_count": 1,
        },
    )

    monkeypatch.setattr(
        runner,
        "scan_multiple_stocks",
        lambda **kwargs: {
            "qualified": [],
            "watchlist": [],
            "rejected": [],
            "blocked": [
                {
                    "symbol": "AAA",
                    "status": "BLOCKED",
                    "reason": "ANALYSIS_ERROR",
                }
            ],
            "qualified_count": 0,
            "watchlist_count": 0,
            "rejected_count": 0,
            "blocked_count": 1,
            "analyzed_count": 0,
            "total_count": 1,
        },
    )

    result = runner.run_market_scan(
        symbols=["AAA"],
        capital=100000,
        risk_percent=0.5,
    )

    assert result[
        "blocked_count"
    ] == 1

    assert result[
        "blocked"
    ][0]["reason"] == (
        "ANALYSIS_ERROR"
    )

    assert result[
        "analyzed_count"
    ] == 0


def test_no_ready_items_returns_clean_result(
    monkeypatch,
):

    monkeypatch.setattr(
        runner,
        "build_multi_stock_scan_inputs",
        lambda **kwargs: {
            "ready": [],
            "blocked": [
                {
                    "symbol": "BAD",
                    "status": "BLOCKED",
                    "reason": "DATA_BUILD_ERROR",
                }
            ],
            "ready_count": 0,
            "blocked_count": 1,
            "total_count": 1,
        },
    )

    result = runner.run_market_scan(
        symbols=["BAD"],
        capital=100000,
        risk_percent=0.5,
    )

    assert result[
        "qualified_count"
    ] == 0

    assert result[
        "watchlist_count"
    ] == 0

    assert result[
        "rejected_count"
    ] == 0

    assert result[
        "blocked_count"
    ] == 1

    assert result[
        "analyzed_count"
    ] == 0

    assert result[
        "total_count"
    ] == 1