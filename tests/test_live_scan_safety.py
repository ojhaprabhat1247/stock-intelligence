from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

import app.data.scan_data_builder as builder

from app.data.data_errors import (
    LivePriceRequiredError,
)
from app.data.provider_router import (
    RoutedLivePrice,
    RoutedMarketData,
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


def routed_market():

    data = make_data()

    return RoutedMarketData(
        data=data,
        provider="ANGEL_ONE",
        fetched_at=datetime(
            2026,
            9,
            15,
            10,
            30,
            tzinfo=IST,
        ),
        latest_timestamp=pd.Timestamp(
            data.index[-1]
        ),
        is_live_capable=True,
    )


def make_live_result(
    *,
    price=1234.50,
    provider="ANGEL_ONE_WS",
    fetched_at=None,
    exchange_timestamp=None,
    freshness_verified=True,
):

    if fetched_at is None:
        fetched_at = datetime(
            2026,
            9,
            15,
            10,
            30,
            tzinfo=IST,
        )

    if exchange_timestamp is None:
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
        fetched_at=fetched_at,
        exchange_timestamp=exchange_timestamp,
        freshness_verified=freshness_verified,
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
        "get_market_session",
        lambda **kwargs: "OPEN",
    )

    monkeypatch.setattr(
        builder,
        "route_market_data",
        lambda **kwargs:
            routed_market(),
    )


def test_valid_verified_quote_passes(
    monkeypatch,
):

    install_base_mocks(
        monkeypatch
    )

    live_result = (
        make_live_result()
    )

    monkeypatch.setattr(
        builder,
        "route_live_price",
        lambda **kwargs:
            live_result,
    )

    result = (
        builder.build_stock_scan_input(
            symbol="AAA",
            providers=[
                "ANGEL_ONE"
            ],
        )
    )

    assert result["live_price"] == 1234.50

    assert (
        result["live_price_provider"]
        == "ANGEL_ONE_WS"
    )

    assert (
        result[
            "live_price_freshness_verified"
        ]
        is True
    )

    assert (
        result[
            "live_price_exchange_timestamp"
        ]
        == live_result.exchange_timestamp
    )


def test_unverified_quote_blocks(
    monkeypatch,
):

    install_base_mocks(
        monkeypatch
    )

    live_result = (
        make_live_result(
            freshness_verified=False,
        )
    )

    monkeypatch.setattr(
        builder,
        "route_live_price",
        lambda **kwargs:
            live_result,
    )

    with pytest.raises(
        LivePriceRequiredError,
        match="LIVE PRICE REQUIRED",
    ):
        builder.build_stock_scan_input(
            symbol="AAA",
            providers=[
                "ANGEL_ONE"
            ],
        )


def test_missing_exchange_timestamp_blocks(
    monkeypatch,
):

    install_base_mocks(
        monkeypatch
    )

    live_result = (
        make_live_result()
    )

    object.__setattr__(
        live_result,
        "exchange_timestamp",
        None,
    )

    monkeypatch.setattr(
        builder,
        "route_live_price",
        lambda **kwargs:
            live_result,
    )

    with pytest.raises(
        LivePriceRequiredError,
        match="LIVE PRICE REQUIRED",
    ):
        builder.build_stock_scan_input(
            symbol="AAA",
            providers=[
                "ANGEL_ONE"
            ],
        )


def test_naive_exchange_timestamp_blocks(
    monkeypatch,
):

    install_base_mocks(
        monkeypatch
    )

    live_result = make_live_result(
        exchange_timestamp=datetime(
            2026,
            9,
            15,
            10,
            29,
            58,
        ),
    )

    monkeypatch.setattr(
        builder,
        "route_live_price",
        lambda **kwargs:
            live_result,
    )

    with pytest.raises(
        LivePriceRequiredError,
        match="LIVE PRICE REQUIRED",
    ):
        builder.build_stock_scan_input(
            symbol="AAA",
            providers=[
                "ANGEL_ONE"
            ],
        )


@pytest.mark.parametrize(
    "bad_price",
    [
        0.0,
        -1.0,
        float("nan"),
        float("inf"),
        float("-inf"),
    ],
)
def test_invalid_live_price_blocks(
    monkeypatch,
    bad_price,
):

    install_base_mocks(
        monkeypatch
    )

    live_result = make_live_result(
        price=bad_price,
    )

    monkeypatch.setattr(
        builder,
        "route_live_price",
        lambda **kwargs:
            live_result,
    )

    with pytest.raises(
        LivePriceRequiredError,
        match="LIVE PRICE REQUIRED",
    ):
        builder.build_stock_scan_input(
            symbol="AAA",
            providers=[
                "ANGEL_ONE"
            ],
        )


def test_missing_provider_blocks(
    monkeypatch,
):

    install_base_mocks(
        monkeypatch
    )

    live_result = make_live_result(
        provider="   ",
    )

    monkeypatch.setattr(
        builder,
        "route_live_price",
        lambda **kwargs:
            live_result,
    )

    with pytest.raises(
        LivePriceRequiredError,
        match="LIVE PRICE REQUIRED",
    ):
        builder.build_stock_scan_input(
            symbol="AAA",
            providers=[
                "ANGEL_ONE"
            ],
        )


def test_naive_fetched_at_blocks(
    monkeypatch,
):

    install_base_mocks(
        monkeypatch
    )

    live_result = make_live_result(
        fetched_at=datetime(
            2026,
            9,
            15,
            10,
            30,
        ),
    )

    monkeypatch.setattr(
        builder,
        "route_live_price",
        lambda **kwargs:
            live_result,
    )

    with pytest.raises(
        LivePriceRequiredError,
        match="LIVE PRICE REQUIRED",
    ):
        builder.build_stock_scan_input(
            symbol="AAA",
            providers=[
                "ANGEL_ONE"
            ],
        )