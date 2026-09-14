from datetime import datetime

import pandas as pd
import pytest

import app.data.scan_data_builder as builder

from app.data.data_errors import (
    DataAlignmentError,
    DataFreshnessError,
    DataProviderError,
    LiveProviderRequiredError,
)
from app.data.provider_router import (
    RoutedMarketData,
)


def make_data(
    rows: int = 252,
    end_date: str = "2026-09-11",
) -> pd.DataFrame:

    index = pd.date_range(
        end=end_date,
        periods=rows,
        freq="B",
    )

    return pd.DataFrame(
        {
            "Open": [100.0] * rows,
            "High": [102.0] * rows,
            "Low": [99.0] * rows,
            "Close": [101.0] * rows,
            "Volume": [100000] * rows,
        },
        index=index,
    )


def fake_config(
    symbol="AAA",
    sector="IT",
):

    return {
        "symbol": symbol,
        "exchange": "NSE",
        "sector": sector,
        "market_benchmark": "^NSEI",
        "sector_benchmark": (
            "^CNXIT"
            if sector == "IT"
            else "^NSEBANK"
        ),
    }


def closed_time():

    return datetime(
        2026,
        9,
        14,
        12,
        0,
    )


def routed(
    provider="YAHOO",
    data=None,
    live=False,
):

    if data is None:
        data = make_data()

    return RoutedMarketData(
        data=data.copy(),
        provider=provider,
        fetched_at=closed_time(),
        latest_timestamp=(
            pd.Timestamp(
                data.index[-1]
            )
        ),
        is_live_capable=live,
    )


def install_basic_mocks(
    monkeypatch,
):

    monkeypatch.setattr(
        builder,
        "get_stock_config",
        lambda symbol: (
            fake_config(symbol)
        ),
    )

    monkeypatch.setattr(
        builder,
        "build_ticker",
        lambda symbol, exchange:
            f"{symbol}.NS",
    )

    def fake_route(
        ticker,
        exchange,
        providers,
        period="1y",
        interval="1d",
        current_time=None,
        data_type="STOCK",
    ):
        return routed(
            provider=providers[0]
        )

    monkeypatch.setattr(
        builder,
        "route_market_data",
        fake_route,
    )


def test_build_stock_scan_input_success(
    monkeypatch,
):

    install_basic_mocks(
        monkeypatch
    )

    result = (
        builder
        .build_stock_scan_input(
            "AAA",
            current_time=(
                closed_time()
            ),
        )
    )

    assert (
        result["symbol"]
        == "AAA"
    )

    assert (
        result["exchange"]
        == "NSE"
    )

    assert (
        result["provider_chain"]
        == ["YAHOO"]
    )

    assert (
        result["stock_provider"]
        == "YAHOO"
    )

    assert (
        result["market_provider"]
        == "YAHOO"
    )

    assert (
        result["sector_provider"]
        == "YAHOO"
    )

    assert not (
        result["stock_data"]
        .empty
    )


def test_old_single_provider_argument_still_works(
    monkeypatch,
):

    install_basic_mocks(
        monkeypatch
    )

    result = (
        builder
        .build_stock_scan_input(
            symbol="AAA",
            provider="YAHOO",
            current_time=(
                closed_time()
            ),
        )
    )

    assert (
        result["provider_chain"]
        == ["YAHOO"]
    )


def test_provider_list_takes_priority(
    monkeypatch,
):

    install_basic_mocks(
        monkeypatch
    )

    result = (
        builder
        .build_stock_scan_input(
            symbol="AAA",
            provider="YAHOO",
            providers=[
                "BROKER_A",
                "YAHOO",
            ],
            current_time=(
                closed_time()
            ),
        )
    )

    assert (
        result["provider_chain"]
        == [
            "BROKER_A",
            "YAHOO",
        ]
    )

    assert (
        result["stock_provider"]
        == "BROKER_A"
    )


def test_provider_chain_normalized():

    result = (
        builder
        ._resolve_provider_chain(
            providers=[
                " yahoo ",
                "YAHOO",
                " broker_a ",
            ]
        )
    )

    assert result == [
        "YAHOO",
        "BROKER_A",
    ]


def test_invalid_provider_list_raises():

    with pytest.raises(
        ValueError,
        match="Providers must be a list",
    ):
        builder._resolve_provider_chain(
            providers="YAHOO"
        )


def test_empty_provider_list_raises():

    with pytest.raises(
        ValueError,
        match=(
            "At least one provider "
            "is required"
        ),
    ):
        builder._resolve_provider_chain(
            providers=[]
        )


def test_invalid_symbols_type_raises():

    with pytest.raises(
        ValueError,
        match="Symbols must be a list",
    ):
        builder.build_multi_stock_scan_inputs(
            "AAA"
        )


def test_empty_symbol_list_is_valid():

    result = (
        builder
        .build_multi_stock_scan_inputs(
            []
        )
    )

    assert (
        result["ready_count"]
        == 0
    )

    assert (
        result["blocked_count"]
        == 0
    )

    assert (
        result["total_count"]
        == 0
    )


def test_provider_fallback_metadata_preserved(
    monkeypatch,
):

    monkeypatch.setattr(
        builder,
        "get_stock_config",
        lambda symbol:
            fake_config(symbol),
    )

    monkeypatch.setattr(
        builder,
        "build_ticker",
        lambda symbol, exchange:
            f"{symbol}.NS",
    )

    def fake_route(
        ticker,
        exchange,
        providers,
        period="1y",
        interval="1d",
        current_time=None,
        data_type="STOCK",
    ):

        if data_type == "STOCK":
            return routed(
                provider="BROKER_B"
            )

        if ticker == "^NSEI":
            return routed(
                provider="BROKER_A"
            )

        return routed(
            provider="BROKER_B"
        )

    monkeypatch.setattr(
        builder,
        "route_market_data",
        fake_route,
    )

    result = (
        builder
        .build_stock_scan_input(
            "AAA",
            providers=[
                "BROKER_A",
                "BROKER_B",
            ],
        )
    )

    assert (
        result["stock_provider"]
        == "BROKER_B"
    )

    assert (
        result["market_provider"]
        == "BROKER_A"
    )

    assert (
        result["sector_provider"]
        == "BROKER_B"
    )


def test_live_provider_required_classification(
    monkeypatch,
):

    def fake_build(
        *args,
        **kwargs,
    ):
        raise (
            LiveProviderRequiredError(
                "LIVE PROVIDER REQUIRED"
            )
        )

    monkeypatch.setattr(
        builder,
        "build_stock_scan_input",
        fake_build,
    )

    result = (
        builder
        .build_multi_stock_scan_inputs(
            ["AAA"]
        )
    )

    assert (
        result["blocked"][0][
            "reason"
        ]
        == "LIVE_PROVIDER_REQUIRED"
    )


def test_freshness_error_classification(
    monkeypatch,
):

    def fake_build(
        *args,
        **kwargs,
    ):
        raise DataFreshnessError(
            "STALE MARKET DATA"
        )

    monkeypatch.setattr(
        builder,
        "build_stock_scan_input",
        fake_build,
    )

    result = (
        builder
        .build_multi_stock_scan_inputs(
            ["AAA"]
        )
    )

    assert (
        result["blocked"][0][
            "reason"
        ]
        == "DATA_FRESHNESS_ERROR"
    )


def test_provider_error_classification(
    monkeypatch,
):

    def fake_build(
        *args,
        **kwargs,
    ):
        raise DataProviderError(
            "provider failed"
        )

    monkeypatch.setattr(
        builder,
        "build_stock_scan_input",
        fake_build,
    )

    result = (
        builder
        .build_multi_stock_scan_inputs(
            ["AAA"]
        )
    )

    assert (
        result["blocked"][0][
            "reason"
        ]
        == "DATA_PROVIDER_ERROR"
    )


def test_alignment_error_classification(
    monkeypatch,
):

    def fake_build(
        *args,
        **kwargs,
    ):
        raise DataAlignmentError(
            "alignment failed"
        )

    monkeypatch.setattr(
        builder,
        "build_stock_scan_input",
        fake_build,
    )

    result = (
        builder
        .build_multi_stock_scan_inputs(
            ["AAA"]
        )
    )

    assert (
        result["blocked"][0][
            "reason"
        ]
        == "DATA_ALIGNMENT_ERROR"
    )


def test_common_date_alignment(
    monkeypatch,
):

    stock = make_data(
        rows=252
    )

    market = make_data(
        rows=250
    )

    sector = make_data(
        rows=245
    )

    monkeypatch.setattr(
        builder,
        "get_stock_config",
        lambda symbol:
            fake_config(symbol),
    )

    monkeypatch.setattr(
        builder,
        "build_ticker",
        lambda symbol, exchange:
            f"{symbol}.NS",
    )

    def fake_route(
        ticker,
        exchange,
        providers,
        period="1y",
        interval="1d",
        current_time=None,
        data_type="STOCK",
    ):

        if data_type == "STOCK":
            return routed(
                data=stock
            )

        if ticker == "^NSEI":
            return routed(
                data=market
            )

        return routed(
            data=sector
        )

    monkeypatch.setattr(
        builder,
        "route_market_data",
        fake_route,
    )

    result = (
        builder
        .build_stock_scan_input(
            "AAA"
        )
    )

    assert (
        len(result["stock_data"])
        == 245
    )

    assert (
        result["stock_data"]
        .index
        .equals(
            result[
                "market_data"
            ].index
        )
    )

    assert (
        result["market_data"]
        .index
        .equals(
            result[
                "sector_data"
            ].index
        )
    )


def test_benchmark_cache_reused_for_same_sector(
    monkeypatch,
):

    data = make_data()

    configs = {
        "AAA": fake_config(
            "AAA",
            "IT",
        ),
        "BBB": fake_config(
            "BBB",
            "IT",
        ),
    }

    monkeypatch.setattr(
        builder,
        "get_stock_config",
        lambda symbol:
            configs[symbol],
    )

    monkeypatch.setattr(
        builder,
        "build_ticker",
        lambda symbol, exchange:
            f"{symbol}.NS",
    )

    benchmark_calls = []

    def fake_route(
        ticker,
        exchange,
        providers,
        period="1y",
        interval="1d",
        current_time=None,
        data_type="STOCK",
    ):

        if data_type == "BENCHMARK":
            benchmark_calls.append(
                ticker
            )

        return routed(
            data=data
        )

    monkeypatch.setattr(
        builder,
        "route_market_data",
        fake_route,
    )

    result = (
        builder
        .build_multi_stock_scan_inputs(
            [
                "AAA",
                "BBB",
            ]
        )
    )

    assert (
        result["ready_count"]
        == 2
    )

    assert (
        benchmark_calls.count(
            "^NSEI"
        )
        == 1
    )

    assert (
        benchmark_calls.count(
            "^CNXIT"
        )
        == 1
    )

    assert len(
        benchmark_calls
    ) == 2


def test_different_sector_gets_separate_cache(
    monkeypatch,
):

    data = make_data()

    configs = {
        "AAA": fake_config(
            "AAA",
            "IT",
        ),
        "BBB": fake_config(
            "BBB",
            "BANKING",
        ),
    }

    monkeypatch.setattr(
        builder,
        "get_stock_config",
        lambda symbol:
            configs[symbol],
    )

    monkeypatch.setattr(
        builder,
        "build_ticker",
        lambda symbol, exchange:
            f"{symbol}.NS",
    )

    benchmark_calls = []

    def fake_route(
        ticker,
        exchange,
        providers,
        period="1y",
        interval="1d",
        current_time=None,
        data_type="STOCK",
    ):

        if data_type == "BENCHMARK":
            benchmark_calls.append(
                ticker
            )

        return routed(
            data=data
        )

    monkeypatch.setattr(
        builder,
        "route_market_data",
        fake_route,
    )

    result = (
        builder
        .build_multi_stock_scan_inputs(
            [
                "AAA",
                "BBB",
            ]
        )
    )

    assert (
        result["ready_count"]
        == 2
    )

    assert (
        benchmark_calls.count(
            "^NSEI"
        )
        == 1
    )

    assert (
        benchmark_calls.count(
            "^CNXIT"
        )
        == 1
    )

    assert (
        benchmark_calls.count(
            "^NSEBANK"
        )
        == 1
    )

    assert len(
        benchmark_calls
    ) == 3


def test_cache_is_provider_chain_aware(
    monkeypatch,
):

    cache = {}

    calls = {
        "count": 0
    }

    def fake_route(
        **kwargs,
    ):

        calls["count"] += 1

        return routed(
            provider=(
                kwargs[
                    "providers"
                ][0]
            )
        )

    monkeypatch.setattr(
        builder,
        "route_market_data",
        fake_route,
    )

    first = (
        builder
        ._get_routed_benchmark(
            ticker="^NSEI",
            exchange="NSE",
            providers=["A", "B"],
            period="1y",
            interval="1d",
            current_time=None,
            benchmark_cache=cache,
        )
    )

    second = (
        builder
        ._get_routed_benchmark(
            ticker="^NSEI",
            exchange="NSE",
            providers=["B", "A"],
            period="1y",
            interval="1d",
            current_time=None,
            benchmark_cache=cache,
        )
    )

    assert first.provider == "A"
    assert second.provider == "B"

    assert (
        calls["count"]
        == 2
    )


def test_cached_dataframe_is_copied(
    monkeypatch,
):

    cache = {}

    def fake_route(
        **kwargs,
    ):
        return routed()

    monkeypatch.setattr(
        builder,
        "route_market_data",
        fake_route,
    )

    first = (
        builder
        ._get_routed_benchmark(
            ticker="^NSEI",
            exchange="NSE",
            providers=["YAHOO"],
            period="1y",
            interval="1d",
            current_time=None,
            benchmark_cache=cache,
        )
    )

    first.data.iloc[
        0,
        first.data.columns
        .get_loc("Close")
    ] = 9999

    second = (
        builder
        ._get_routed_benchmark(
            ticker="^NSEI",
            exchange="NSE",
            providers=["YAHOO"],
            period="1y",
            interval="1d",
            current_time=None,
            benchmark_cache=cache,
        )
    )

    assert (
        second.data.iloc[0][
            "Close"
        ]
        != 9999
    )