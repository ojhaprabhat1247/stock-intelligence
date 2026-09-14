from datetime import datetime

import pandas as pd
import pytest

import app.analysis.multi_stock_scanner as multi
import app.analysis.market_scan_runner as runner
import app.analysis.scan_pipeline as pipeline


def frame():

    index = pd.date_range(
        end="2026-09-11",
        periods=252,
        freq="B",
    )

    return pd.DataFrame(
        {
            "Open": [100.0] * 252,
            "High": [102.0] * 252,
            "Low": [99.0] * 252,
            "Close": [101.0] * 252,
            "Volume": [1000] * 252,
        },
        index=index,
    )


def test_open_pipeline_rejects_missing_live_price():

    with pytest.raises(
        ValueError,
        match=(
            "OPEN MARKET SCAN REQUIRES"
        ),
    ):
        pipeline._validate_live_price(
            market_session="OPEN",
            live_price=None,
        )


def test_closed_pipeline_does_not_require_live_price():

    pipeline._validate_live_price(
        market_session="CLOSED",
        live_price=None,
    )


def test_multi_scanner_uses_each_stock_market_data(
    monkeypatch,
):

    market_a = frame()
    market_b = frame()

    market_b[
        "Close"
    ] = 200.0

    captured = []

    def fake_build_scan_record(
        symbol,
        stock_data,
        market_data,
        sector_data,
        capital,
        risk_percent,
        market_session="CLOSED",
        live_price=None,
        data_sources=None,
        data_timestamps=None,
    ):

        captured.append({
            "symbol": symbol,
            "market_close": float(
                market_data[
                    "Close"
                ].iloc[-1]
            ),
            "market_session": (
                market_session
            ),
            "live_price": (
                live_price
            ),
            "data_sources": (
                data_sources
            ),
        })

        return {
            "symbol": symbol,
            "decision": "REJECT",
            "ranking_score": 0.0,
            "ranking_classification": (
                "REJECT"
            ),
        }

    monkeypatch.setattr(
        multi,
        "build_scan_record",
        fake_build_scan_record,
    )

    monkeypatch.setattr(
        multi,
        "rank_scan_results",
        lambda records: {
            "qualified": [],
            "watchlist": [],
            "rejected": records,
            "qualified_count": 0,
            "watchlist_count": 0,
            "rejected_count": len(
                records
            ),
        },
    )

    stock_data = frame()
    sector_data = frame()

    result = (
        multi.scan_multiple_stocks(
            stocks=[
                {
                    "symbol": "AAA",
                    "stock_data": (
                        stock_data
                    ),
                    "market_data": (
                        market_a
                    ),
                    "sector_data": (
                        sector_data
                    ),
                    "market_session": (
                        "CLOSED"
                    ),
                },
                {
                    "symbol": "BBB",
                    "stock_data": (
                        stock_data
                    ),
                    "market_data": (
                        market_b
                    ),
                    "sector_data": (
                        sector_data
                    ),
                    "market_session": (
                        "CLOSED"
                    ),
                },
            ],
            capital=100000,
            risk_percent=1,
        )
    )

    assert (
        result[
            "analyzed_count"
        ]
        == 2
    )

    assert (
        captured[0][
            "market_close"
        ]
        == 101.0
    )

    assert (
        captured[1][
            "market_close"
        ]
        == 200.0
    )


def test_multi_scanner_blocks_open_without_live_price():

    result = (
        multi.scan_multiple_stocks(
            stocks=[
                {
                    "symbol": "AAA",
                    "stock_data": frame(),
                    "market_data": frame(),
                    "sector_data": frame(),
                    "market_session": (
                        "OPEN"
                    ),
                    "live_price": None,
                }
            ],
            capital=100000,
            risk_percent=1,
        )
    )

    assert (
        result[
            "analyzed_count"
        ]
        == 0
    )

    assert (
        result[
            "blocked_count"
        ]
        == 1
    )

    assert (
        result[
            "blocked"
        ][0][
            "reason"
        ]
        == "LIVE_PRICE_REQUIRED"
    )


def test_multi_scanner_passes_provenance(
    monkeypatch,
):

    captured = {}

    def fake_build_scan_record(
        **kwargs,
    ):

        captured.update(
            kwargs
        )

        return {
            "symbol": kwargs[
                "symbol"
            ],
            "decision": "REJECT",
            "ranking_score": 0.0,
            "ranking_classification": (
                "REJECT"
            ),
        }

    monkeypatch.setattr(
        multi,
        "build_scan_record",
        fake_build_scan_record,
    )

    monkeypatch.setattr(
        multi,
        "rank_scan_results",
        lambda records: {
            "qualified": [],
            "watchlist": [],
            "rejected": records,
            "qualified_count": 0,
            "watchlist_count": 0,
            "rejected_count": len(
                records
            ),
        },
    )

    now = datetime(
        2026,
        9,
        15,
        10,
        30,
    )

    result = (
        multi.scan_multiple_stocks(
            stocks=[
                {
                    "symbol": "AAA",
                    "stock_data": frame(),
                    "market_data": frame(),
                    "sector_data": frame(),

                    "market_session": (
                        "OPEN"
                    ),

                    "live_price": (
                        500.0
                    ),

                    "stock_provider": (
                        "BROKER_B"
                    ),

                    "market_provider": (
                        "BROKER_A"
                    ),

                    "sector_provider": (
                        "BROKER_C"
                    ),

                    "live_price_provider": (
                        "BROKER_D"
                    ),

                    "stock_latest_timestamp": (
                        now
                    ),

                    "market_latest_timestamp": (
                        now
                    ),

                    "sector_latest_timestamp": (
                        now
                    ),

                    "live_price_fetched_at": (
                        now
                    ),
                }
            ],
            capital=100000,
            risk_percent=1,
        )
    )

    assert (
        result[
            "analyzed_count"
        ]
        == 1
    )

    assert (
        captured[
            "live_price"
        ]
        == 500.0
    )

    assert (
        captured[
            "market_session"
        ]
        == "OPEN"
    )

    assert (
        captured[
            "data_sources"
        ][
            "stock"
        ]
        == "BROKER_B"
    )

    assert (
        captured[
            "data_sources"
        ][
            "market"
        ]
        == "BROKER_A"
    )

    assert (
        captured[
            "data_sources"
        ][
            "sector"
        ]
        == "BROKER_C"
    )

    assert (
        captured[
            "data_sources"
        ][
            "live_price"
        ]
        == "BROKER_D"
    )


def test_runner_passes_per_stock_data(
    monkeypatch,
):

    market_a = frame()
    market_b = frame()

    market_b[
        "Close"
    ] = 200.0

    fake_build_result = {
        "ready": [
            {
                "symbol": "AAA",
                "stock_data": frame(),
                "market_data": market_a,
                "sector_data": frame(),
                "market_session": (
                    "CLOSED"
                ),
                "live_price": None,
            },
            {
                "symbol": "BBB",
                "stock_data": frame(),
                "market_data": market_b,
                "sector_data": frame(),
                "market_session": (
                    "CLOSED"
                ),
                "live_price": None,
            },
        ],

        "blocked": [],

        "ready_count": 2,

        "blocked_count": 0,

        "total_count": 2,
    }

    monkeypatch.setattr(
        runner,
        "build_multi_stock_scan_inputs",
        lambda **kwargs:
            fake_build_result,
    )

    captured = {}

    def fake_scan(
        stocks,
        capital,
        risk_percent,
        market_data=None,
    ):

        captured[
            "stocks"
        ] = stocks

        return {
            "qualified": [],
            "watchlist": [],
            "rejected": [],
            "blocked": [],
            "qualified_count": 0,
            "watchlist_count": 0,
            "rejected_count": 0,
            "blocked_count": 0,
            "analyzed_count": 2,
            "total_count": 2,
        }

    monkeypatch.setattr(
        runner,
        "scan_multiple_stocks",
        fake_scan,
    )

    result = (
        runner.run_market_scan(
            symbols=[
                "AAA",
                "BBB",
            ],
            capital=100000,
            risk_percent=1,
        )
    )

    stocks = captured[
        "stocks"
    ]

    assert (
        stocks[0][
            "market_data"
        ]
        is market_a
    )

    assert (
        stocks[1][
            "market_data"
        ]
        is market_b
    )

    assert (
        result[
            "analyzed_count"
        ]
        == 2
    )


def test_runner_combines_builder_and_scanner_blocks(
    monkeypatch,
):

    monkeypatch.setattr(
        runner,
        "build_multi_stock_scan_inputs",
        lambda **kwargs: {
            "ready": [
                {
                    "symbol": "AAA",
                    "stock_data": frame(),
                    "market_data": frame(),
                    "sector_data": frame(),
                    "market_session": (
                        "CLOSED"
                    ),
                    "live_price": None,
                }
            ],

            "blocked": [
                {
                    "symbol": "BBB",
                    "status": "BLOCKED",
                    "reason": (
                        "DATA_PROVIDER_ERROR"
                    ),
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
            "rejected": [],
            "blocked": [
                {
                    "symbol": "AAA",
                    "status": "BLOCKED",
                    "reason": (
                        "ANALYSIS_ERROR"
                    ),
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

    result = (
        runner.run_market_scan(
            symbols=[
                "AAA",
                "BBB",
            ],
            capital=100000,
            risk_percent=1,
        )
    )

    assert (
        result[
            "blocked_count"
        ]
        == 2
    )

    assert (
        len(
            result[
                "blocked"
            ]
        )
        == 2
    )