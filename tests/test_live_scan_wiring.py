from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

import app.data.scan_data_builder as builder

from app.data.data_errors import (
    LivePriceRequiredError,
)

from app.data.provider_router import (
    RoutedMarketData,
    RoutedLivePrice,
)


IST = ZoneInfo("Asia/Kolkata")


def make_data(
    rows: int = 252,
) -> pd.DataFrame:

    index = pd.date_range(
        end="2026-09-11",
        periods=rows,
        freq="B",
    )

    return pd.DataFrame(
        {
            "Open": [100.0] * rows,
            "High": [102.0] * rows,
            "Low": [99.0] * rows,
            "Close": [101.0] * rows,
            "Volume": [1000] * rows,
        },
        index=index,
    )


def config():

    return {
        "symbol": "AAA",
        "exchange": "NSE",
        "sector": "IT",
        "market_benchmark": "^NSEI",
        "sector_benchmark": "^CNXIT",
    }


def routed_market(
    provider="BROKER_A",
):

    data = make_data()

    return RoutedMarketData(
        data=data,
        provider=provider,
        fetched_at=datetime(
            2026,
            9,
            15,
            10,
            30,
        ),
        latest_timestamp=pd.Timestamp(
            data.index[-1]
        ),
        is_live_capable=True,
    )


def verified_live_price(
    price: float = 1234.50,
    provider: str = "BROKER_B",
) -> RoutedLivePrice:

    exchange_timestamp = datetime(
        2026,
        9,
        15,
        10,
        29,
        58,
        tzinfo=IST,
    )

    return RoutedLivePrice(
        price=price,
        provider=provider,
        fetched_at=datetime(
            2026,
            9,
            15,
            10,
            30,
            tzinfo=IST,
        ),
        exchange_timestamp=exchange_timestamp,
        freshness_verified=True,
    )


def install_base_mocks(
    monkeypatch,
):

    monkeypatch.setattr(
        builder,
        "get_stock_config",
        lambda symbol: config(),
    )

    monkeypatch.setattr(
        builder,
        "build_ticker",
        lambda symbol, exchange:
            f"{symbol}.NS",
    )

    monkeypatch.setattr(
        builder,
        "route_market_data",
        lambda **kwargs:
            routed_market(),
    )


def test_closed_market_does_not_request_live_price(
    monkeypatch,
):

    install_base_mocks(
        monkeypatch
    )

    monkeypatch.setattr(
        builder,
        "get_market_session",
        lambda **kwargs:
            "CLOSED_HOLIDAY",
    )

    called = {
        "live_price": False
    }

    def fake_live_price(
        **kwargs,
    ):

        called[
            "live_price"
        ] = True

        raise AssertionError(
            "Live price must not "
            "be requested."
        )

    monkeypatch.setattr(
        builder,
        "route_live_price",
        fake_live_price,
    )

    result = (
        builder
        .build_stock_scan_input(
            symbol="AAA",
            providers=[
                "BROKER_A"
            ],
        )
    )

    assert (
        result["market_session"]
        == "CLOSED_HOLIDAY"
    )

    assert (
        result["live_price"]
        is None
    )

    assert (
        result[
            "live_price_provider"
        ]
        is None
    )

    assert (
        called["live_price"]
        is False
    )


def test_open_market_verified_live_price_is_propagated(
    monkeypatch,
):

    install_base_mocks(
        monkeypatch
    )

    monkeypatch.setattr(
        builder,
        "get_market_session",
        lambda **kwargs:
            "OPEN",
    )

    monkeypatch.setattr(
        builder,
        "route_live_price",
        lambda **kwargs:
            verified_live_price(
                price=1234.50,
                provider="BROKER_B",
            ),
    )

    result = (
        builder
        .build_stock_scan_input(
            symbol="AAA",
            providers=[
                "BROKER_A",
                "BROKER_B",
            ],
        )
    )

    assert (
        result["market_session"]
        == "OPEN"
    )

    assert (
        result["live_price"]
        == 1234.50
    )

    assert (
        result[
            "live_price_provider"
        ]
        == "BROKER_B"
    )


def test_verified_live_price_contains_exchange_timestamp():

    routed = verified_live_price()

    assert (
        routed.exchange_timestamp
        == datetime(
            2026,
            9,
            15,
            10,
            29,
            58,
            tzinfo=IST,
        )
    )

    assert (
        routed.freshness_verified
        is True
    )


def test_open_market_missing_live_price_blocks(
    monkeypatch,
):

    install_base_mocks(
        monkeypatch
    )

    monkeypatch.setattr(
        builder,
        "get_market_session",
        lambda **kwargs:
            "OPEN",
    )

    def fail_live_price(
        **kwargs,
    ):
        raise RuntimeError(
            "quote unavailable"
        )

    monkeypatch.setattr(
        builder,
        "route_live_price",
        fail_live_price,
    )

    with pytest.raises(
        LivePriceRequiredError,
        match="LIVE PRICE REQUIRED",
    ):
        builder.build_stock_scan_input(
            symbol="AAA",
            providers=[
                "BROKER_A"
            ],
        )


def test_open_market_unverified_live_price_blocks(
    monkeypatch,
):

    install_base_mocks(
        monkeypatch
    )

    monkeypatch.setattr(
        builder,
        "get_market_session",
        lambda **kwargs:
            "OPEN",
    )

    def fake_unverified_price(
        **kwargs,
    ):

        raise LivePriceRequiredError(
            "VERIFIED LIVE QUOTE REQUIRED"
        )

    monkeypatch.setattr(
        builder,
        "route_live_price",
        fake_unverified_price,
    )

    with pytest.raises(
        LivePriceRequiredError,
        match="LIVE PRICE REQUIRED",
    ):
        builder.build_stock_scan_input(
            symbol="AAA",
            providers=[
                "BROKER_A"
            ],
        )


def test_live_price_error_is_classified():

    error = LivePriceRequiredError(
        "live quote unavailable"
    )

    assert (
        builder
        ._classify_build_error(
            error
        )
        == "LIVE_PRICE_REQUIRED"
    )


def test_provider_provenance_preserved(
    monkeypatch,
):

    monkeypatch.setattr(
        builder,
        "get_stock_config",
        lambda symbol: config(),
    )

    monkeypatch.setattr(
        builder,
        "build_ticker",
        lambda symbol, exchange:
            f"{symbol}.NS",
    )

    monkeypatch.setattr(
        builder,
        "get_market_session",
        lambda **kwargs:
            "OPEN",
    )

    def fake_market_route(
        ticker,
        exchange,
        providers,
        period="1y",
        interval="1d",
        current_time=None,
        data_type="STOCK",
    ):

        if data_type == "STOCK":
            return routed_market(
                "BROKER_B"
            )

        if ticker == "^NSEI":
            return routed_market(
                "BROKER_A"
            )

        return routed_market(
            "BROKER_C"
        )

    monkeypatch.setattr(
        builder,
        "route_market_data",
        fake_market_route,
    )

    monkeypatch.setattr(
        builder,
        "route_live_price",
        lambda **kwargs:
            verified_live_price(
                price=500.0,
                provider="BROKER_D",
            ),
    )

    result = (
        builder
        .build_stock_scan_input(
            symbol="AAA",
            providers=[
                "BROKER_A",
                "BROKER_B",
                "BROKER_C",
                "BROKER_D",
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
        == "BROKER_C"
    )

    assert (
        result[
            "live_price_provider"
        ]
        == "BROKER_D"
    )