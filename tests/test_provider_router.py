from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

import app.data.provider_router as router

from app.data.data_errors import (
    DataProviderError,
    LiveProviderRequiredError,
)
from app.data.live_quote import (
    IST,
    LiveQuote,
)


def make_intraday_data(
    latest="2026-09-15 10:29:00",
    rows=20,
):

    index = pd.date_range(
        end=latest,
        periods=rows,
        freq="min",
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


class FakeProvider:

    def __init__(
        self,
        name,
        data,
        live=True,
        fail=False,
    ):
        self._name = name
        self.data = data
        self._live = live
        self.fail = fail

    @property
    def name(self):
        return self._name

    @property
    def supports_live_data(self):
        return self._live

    def get_stock_data(
        self,
        **kwargs,
    ):

        if self.fail:
            raise RuntimeError(
                "provider down"
            )

        return self.data.copy()

    def get_benchmark_data(
        self,
        **kwargs,
    ):
        return self.get_stock_data(
            **kwargs
        )


class FakeLiveProvider:

    def __init__(
        self,
        *,
        quote=None,
        fail=False,
    ):
        self.quote = quote
        self.fail = fail
        self.started = False
        self._subscribed = set()

    @property
    def supports_verified_live_quote(self):
        return True

    @property
    def is_running(self):
        return self.started

    @property
    def subscribed_tickers(self):
        return tuple(
            sorted(self._subscribed)
        )

    def start(
        self,
        *,
        wait_for_connection=True,
    ):
        self.started = True

    def subscribe(
        self,
        ticker,
    ):
        self._subscribed.add(
            ticker
        )

    def get_latest_quote(
        self,
        ticker,
    ):

        if self.fail:
            raise RuntimeError(
                "feed unavailable"
            )

        if self.quote is None:
            raise RuntimeError(
                "no quote"
            )

        return self.quote


def market_open_time():

    return datetime(
        2026,
        9,
        15,
        10,
        30,
    )


def verified_quote(
    *,
    ticker="AAA",
    price=1234.50,
):

    timestamp = datetime(
        2026,
        9,
        15,
        10,
        30,
        tzinfo=IST,
    )

    return LiveQuote(
        ticker=ticker,
        price=price,
        exchange_timestamp=timestamp,
        received_at=timestamp,
        provider="ANGEL_ONE_WS",
        symbol_token="12345",
    )


def test_first_provider_success(
    monkeypatch,
):

    provider = FakeProvider(
        "A",
        make_intraday_data(),
    )

    monkeypatch.setattr(
        router,
        "get_market_data_provider",
        lambda name: provider,
    )

    result = router.route_market_data(
        ticker="AAA",
        exchange="NSE",
        providers=["A"],
        period="1d",
        interval="1m",
        current_time=market_open_time(),
    )

    assert result.provider == "A"
    assert not result.data.empty
    assert result.is_live_capable is True


def test_failed_provider_falls_back(
    monkeypatch,
):

    providers = {
        "A": FakeProvider(
            "A",
            make_intraday_data(),
            fail=True,
        ),
        "B": FakeProvider(
            "B",
            make_intraday_data(),
        ),
    }

    monkeypatch.setattr(
        router,
        "get_market_data_provider",
        lambda name: providers[name],
    )

    result = router.route_market_data(
        ticker="AAA",
        exchange="NSE",
        providers=["A", "B"],
        period="1d",
        interval="1m",
        current_time=market_open_time(),
    )

    assert result.provider == "B"


def test_stale_provider_falls_back(
    monkeypatch,
):

    stale = make_intraday_data(
        latest="2026-09-15 10:20:00"
    )

    fresh = make_intraday_data(
        latest="2026-09-15 10:29:00"
    )

    providers = {
        "A": FakeProvider(
            "A",
            stale,
        ),
        "B": FakeProvider(
            "B",
            fresh,
        ),
    }

    monkeypatch.setattr(
        router,
        "get_market_data_provider",
        lambda name: providers[name],
    )

    result = router.route_market_data(
        ticker="AAA",
        exchange="NSE",
        providers=["A", "B"],
        interval="1m",
        current_time=market_open_time(),
    )

    assert result.provider == "B"


def test_non_live_provider_skipped_open_market(
    monkeypatch,
):

    providers = {
        "OLD": FakeProvider(
            "OLD",
            make_intraday_data(),
            live=False,
        ),
        "LIVE": FakeProvider(
            "LIVE",
            make_intraday_data(),
            live=True,
        ),
    }

    monkeypatch.setattr(
        router,
        "get_market_data_provider",
        lambda name: providers[name],
    )

    result = router.route_market_data(
        ticker="AAA",
        exchange="NSE",
        providers=[
            "OLD",
            "LIVE",
        ],
        interval="1m",
        current_time=market_open_time(),
    )

    assert result.provider == "LIVE"


def test_all_non_live_providers_block_open_market(
    monkeypatch,
):

    provider = FakeProvider(
        "OLD",
        make_intraday_data(),
        live=False,
    )

    monkeypatch.setattr(
        router,
        "get_market_data_provider",
        lambda name: provider,
    )

    with pytest.raises(
        LiveProviderRequiredError,
        match="LIVE PROVIDER REQUIRED",
    ):
        router.route_market_data(
            ticker="AAA",
            exchange="NSE",
            providers=["OLD"],
            interval="1m",
            current_time=market_open_time(),
        )


def test_all_live_providers_fail(
    monkeypatch,
):

    provider = FakeProvider(
        "A",
        make_intraday_data(),
        live=True,
        fail=True,
    )

    monkeypatch.setattr(
        router,
        "get_market_data_provider",
        lambda name: provider,
    )

    with pytest.raises(
        DataProviderError,
        match="ALL PROVIDERS FAILED",
    ):
        router.route_market_data(
            ticker="AAA",
            exchange="NSE",
            providers=["A"],
            interval="1m",
            current_time=market_open_time(),
        )


def test_duplicate_provider_names_removed(
    monkeypatch,
):

    calls = {
        "count": 0
    }

    provider = FakeProvider(
        "A",
        make_intraday_data(),
    )

    def fake_factory(name):
        calls["count"] += 1
        return provider

    monkeypatch.setattr(
        router,
        "get_market_data_provider",
        fake_factory,
    )

    result = router.route_market_data(
        ticker="AAA",
        exchange="NSE",
        providers=[
            "A",
            "a",
            " A ",
        ],
        interval="1m",
        current_time=market_open_time(),
    )

    assert result.provider == "A"
    assert calls["count"] == 1


def test_verified_websocket_quote_routes(
    monkeypatch,
):

    provider = FakeLiveProvider(
        quote=verified_quote()
    )

    monkeypatch.setattr(
        router,
        "get_live_quote_provider",
        lambda name: provider,
    )

    result = router.route_live_price(
        ticker="AAA",
        exchange="NSE",
        providers=["ANGEL_ONE"],
        current_time=market_open_time(),
    )

    assert result.price == 1234.50
    assert result.provider == "ANGEL_ONE_WS"
    assert result.freshness_verified is True

    assert result.exchange_timestamp == datetime(
        2026,
        9,
        15,
        10,
        30,
        tzinfo=IST,
    )


def test_live_router_starts_shared_service(
    monkeypatch,
):

    provider = FakeLiveProvider(
        quote=verified_quote()
    )

    monkeypatch.setattr(
        router,
        "get_live_quote_provider",
        lambda name: provider,
    )

    assert provider.started is False

    router.route_live_price(
        ticker="AAA",
        exchange="NSE",
        providers=["ANGEL_ONE"],
        current_time=market_open_time(),
    )

    assert provider.started is True


def test_live_router_subscribes_ticker(
    monkeypatch,
):

    provider = FakeLiveProvider(
        quote=verified_quote()
    )

    monkeypatch.setattr(
        router,
        "get_live_quote_provider",
        lambda name: provider,
    )

    router.route_live_price(
        ticker="AAA",
        exchange="NSE",
        providers=["ANGEL_ONE"],
        current_time=market_open_time(),
    )

    assert (
        "AAA"
        in provider.subscribed_tickers
    )


def test_live_router_does_not_duplicate_subscription(
    monkeypatch,
):

    provider = FakeLiveProvider(
        quote=verified_quote()
    )

    provider.started = True
    provider._subscribed.add(
        "AAA"
    )

    calls = {
        "subscribe": 0
    }

    original = provider.subscribe

    def counting_subscribe(ticker):
        calls["subscribe"] += 1
        original(ticker)

    provider.subscribe = counting_subscribe

    monkeypatch.setattr(
        router,
        "get_live_quote_provider",
        lambda name: provider,
    )

    router.route_live_price(
        ticker="AAA",
        exchange="NSE",
        providers=["ANGEL_ONE"],
        current_time=market_open_time(),
    )

    assert calls["subscribe"] == 0


def test_unmapped_provider_blocks_live_recommendation():

    with pytest.raises(
        LiveProviderRequiredError,
        match="VERIFIED LIVE QUOTE REQUIRED",
    ):
        router.route_live_price(
            ticker="AAA",
            exchange="NSE",
            providers=["YAHOO"],
            current_time=market_open_time(),
        )


def test_failed_live_feed_blocks(
    monkeypatch,
):

    provider = FakeLiveProvider(
        fail=True
    )

    monkeypatch.setattr(
        router,
        "get_live_quote_provider",
        lambda name: provider,
    )

    with pytest.raises(
        LiveProviderRequiredError,
        match="VERIFIED LIVE QUOTE REQUIRED",
    ):
        router.route_live_price(
            ticker="AAA",
            exchange="NSE",
            providers=["ANGEL_ONE"],
            current_time=market_open_time(),
        )


def test_invalid_live_quote_object_blocks(
    monkeypatch,
):

    provider = FakeLiveProvider(
        quote=1234.50
    )

    monkeypatch.setattr(
        router,
        "get_live_quote_provider",
        lambda name: provider,
    )

    with pytest.raises(
        LiveProviderRequiredError,
        match="VERIFIED LIVE QUOTE REQUIRED",
    ):
        router.route_live_price(
            ticker="AAA",
            exchange="NSE",
            providers=["ANGEL_ONE"],
            current_time=market_open_time(),
        )


def test_live_price_request_blocked_when_market_closed():

    closed_time = datetime(
        2026,
        9,
        15,
        16,
        0,
    )

    with pytest.raises(
        LiveProviderRequiredError,
        match="LIVE PRICE REQUEST BLOCKED",
    ):
        router.route_live_price(
            ticker="AAA",
            exchange="NSE",
            providers=["ANGEL_ONE"],
            current_time=closed_time,
        )