from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from app.config.settings import AngelOneSettings
from app.data.providers.angel_one import (
    AngelOneProvider,
)


IST = ZoneInfo("Asia/Kolkata")


class FakeAngelClient:
    def __init__(self):
        self.candle_calls = 0
        self.search_calls = 0

    def searchScrip(
        self,
        exchange,
        symbol,
    ):
        self.search_calls += 1

        return {
            "status": True,
            "data": [
                {
                    "exchange": exchange,
                    "tradingsymbol":
                        f"{symbol}-BE",
                    "symboltoken":
                        "999",
                },
                {
                    "exchange": exchange,
                    "tradingsymbol":
                        f"{symbol}-EQ",
                    "symboltoken":
                        "2885",
                },
            ],
        }

    def ltpData(
        self,
        exchange,
        tradingsymbol,
        symboltoken,
    ):
        return {
            "status": True,
            "data": {
                "ltp": 2500.50,
            },
        }

    def getCandleData(
        self,
        params,
    ):
        self.candle_calls += 1

        return {
            "status": True,
            "data": [
                [
                    "2026-09-10T09:15:00+05:30",
                    100,
                    110,
                    95,
                    108,
                    10000,
                ],
                [
                    "2026-09-11T09:15:00+05:30",
                    108,
                    115,
                    105,
                    112,
                    12000,
                ],
            ],
        }


@pytest.fixture
def provider():
    settings = AngelOneSettings(
        api_key="test",
        client_code="client",
        mpin="1234",
        totp_secret="ABCDEFG",
    )

    return AngelOneProvider(
        settings=settings,
        client=FakeAngelClient(),
        sleep_fn=lambda _: None,
        now_fn=lambda: datetime(
            2026,
            9,
            15,
            12,
            0,
            tzinfo=IST,
        ),
    )


def test_provider_identity(provider):
    assert provider.name == "ANGEL_ONE"
    assert (
        provider.supports_live_data
        is True
    )
    assert (
        provider.supports_live_price
        is True
    )


def test_live_price(provider):
    price = provider.get_live_price(
        "RELIANCE.NS"
    )

    assert price == pytest.approx(
        2500.50
    )


def test_resolver_prefers_eq_series(
    provider,
):
    (
        exchange,
        tradingsymbol,
        token,
    ) = provider._resolve_symbol(
        "RELIANCE.NS"
    )

    assert exchange == "NSE"
    assert (
        tradingsymbol
        == "RELIANCE-EQ"
    )
    assert token == "2885"


def test_symbol_resolution_is_cached(
    provider,
):
    provider._resolve_symbol(
        "RELIANCE.NS"
    )

    provider._resolve_symbol(
        "RELIANCE.NS"
    )

    assert (
        provider._client.search_calls
        == 1
    )


def test_get_ohlcv(provider):
    frame = provider.get_ohlcv(
        "RELIANCE.NS",
        period="1mo",
        interval="1d",
    )

    assert isinstance(
        frame,
        pd.DataFrame,
    )

    assert list(
        frame.columns
    ) == [
        "Open",
        "High",
        "Low",
        "Close",
        "Volume",
    ]

    assert len(frame) == 2

    assert (
        frame.iloc[-1]["Close"]
        == 112
    )


def test_long_period_is_chunked(
    provider,
):
    provider.get_ohlcv(
        "RELIANCE.NS",
        period="2y",
        interval="1d",
    )

    assert (
        provider._client.candle_calls
        >= 2
    )


def test_intraday_period_is_chunked(
    provider,
):
    provider.get_ohlcv(
        "RELIANCE.NS",
        period="3mo",
        interval="5m",
    )

    assert (
        provider._client.candle_calls
        >= 3
    )


def test_duplicate_candles_removed(
    provider,
):
    frame = provider.get_ohlcv(
        "RELIANCE.NS",
        period="2y",
        interval="1d",
    )

    assert (
        frame.index.is_unique
        is True
    )


def test_output_sorted(
    provider,
):
    frame = provider.get_ohlcv(
        "RELIANCE.NS",
        period="1mo",
        interval="1d",
    )

    assert (
        frame.index.is_monotonic_increasing
        is True
    )


def test_empty_ticker_rejected(
    provider,
):
    with pytest.raises(
        ValueError
    ):
        provider.get_live_price("")


def test_unsupported_interval_rejected(
    provider,
):
    with pytest.raises(
        ValueError
    ):
        provider.get_ohlcv(
            "RELIANCE.NS",
            period="1mo",
            interval="2h",
        )


def test_unsupported_period_rejected(
    provider,
):
    with pytest.raises(
        ValueError
    ):
        provider.get_ohlcv(
            "RELIANCE.NS",
            period="10y",
            interval="1d",
        )


def test_invalid_ltp_rejected():
    class BadClient(
        FakeAngelClient
    ):
        def ltpData(
            self,
            exchange,
            tradingsymbol,
            symboltoken,
        ):
            return {
                "status": True,
                "data": {
                    "ltp": -5,
                },
            }

    provider = AngelOneProvider(
        client=BadClient(),
        sleep_fn=lambda _: None,
    )

    with pytest.raises(
        RuntimeError
    ):
        provider.get_live_price(
            "RELIANCE.NS"
        )


def test_retry_on_temporary_exception():
    class RetryClient(
        FakeAngelClient
    ):
        def __init__(self):
            super().__init__()
            self.ltp_attempts = 0

        def ltpData(
            self,
            exchange,
            tradingsymbol,
            symboltoken,
        ):
            self.ltp_attempts += 1

            if self.ltp_attempts < 3:
                raise ConnectionError(
                    "temporary failure"
                )

            return {
                "status": True,
                "data": {
                    "ltp": 100,
                },
            }

    client = RetryClient()

    provider = AngelOneProvider(
        client=client,
        max_retries=3,
        retry_backoff_seconds=0,
        sleep_fn=lambda _: None,
    )

    assert (
        provider.get_live_price(
            "RELIANCE.NS"
        )
        == 100
    )

    assert client.ltp_attempts == 3


def test_retry_exhaustion_blocks():
    class BrokenClient(
        FakeAngelClient
    ):
        def ltpData(
            self,
            exchange,
            tradingsymbol,
            symboltoken,
        ):
            raise ConnectionError(
                "network down"
            )

    provider = AngelOneProvider(
        client=BrokenClient(),
        max_retries=2,
        retry_backoff_seconds=0,
        sleep_fn=lambda _: None,
    )

    with pytest.raises(
        RuntimeError,
        match="after 2 attempts",
    ):
        provider.get_live_price(
            "RELIANCE.NS"
        )


def test_ambiguous_instrument_rejected():
    class AmbiguousClient:
        def searchScrip(
            self,
            exchange,
            symbol,
        ):
            return {
                "status": True,
                "data": [
                    {
                        "exchange": exchange,
                        "tradingsymbol":
                            f"{symbol}-BE",
                        "symboltoken":
                            "1",
                    },
                    {
                        "exchange": exchange,
                        "tradingsymbol":
                            f"{symbol}-BL",
                        "symboltoken":
                            "2",
                    },
                ],
            }

    provider = AngelOneProvider(
        client=AmbiguousClient(),
    )

    with pytest.raises(
        ValueError,
        match="unambiguous",
    ):
        provider._resolve_symbol(
            "RELIANCE.NS"
        )


def test_invalid_constructor_rejected():
    with pytest.raises(ValueError):
        AngelOneProvider(
            client=FakeAngelClient(),
            max_retries=0,
        )
        
def test_websocket_credentials_reuse_single_session(
    monkeypatch,
):
    class AuthClient:
        def __init__(self, api_key):
            self.api_key = api_key
            self.generate_session_calls = 0

        def generateSession(
            self,
            client_code,
            mpin,
            totp,
        ):
            self.generate_session_calls += 1

            return {
                "status": True,
                "data": {
                    "jwtToken": "jwt-test-token",
                    "feedToken": "feed-test-token",
                    "refreshToken": "refresh-test-token",
                },
            }

    created_clients = []

    def fake_smart_connect(api_key):
        client = AuthClient(api_key)
        created_clients.append(client)
        return client

    monkeypatch.setattr(
        "app.data.providers.angel_one.SmartConnect",
        fake_smart_connect,
    )

    settings = AngelOneSettings(
        api_key="test-api-key",
        client_code="client",
        mpin="1234",
        totp_secret="JBSWY3DPEHPK3PXP",
    )

    provider = AngelOneProvider(
        settings=settings,
        sleep_fn=lambda _: None,
    )

    first = provider.get_websocket_credentials()
    second = provider.get_websocket_credentials()

    assert first == (
        "jwt-test-token",
        "feed-test-token",
    )

    assert second == first

    assert len(created_clients) == 1

    assert (
        created_clients[0]
        .generate_session_calls
        == 1
    )


def test_missing_jwt_token_blocks_authentication(
    monkeypatch,
):
    class AuthClient:
        def __init__(self, api_key):
            pass

        def generateSession(
            self,
            client_code,
            mpin,
            totp,
        ):
            return {
                "status": True,
                "data": {
                    "feedToken": "feed-test-token",
                },
            }

    monkeypatch.setattr(
        "app.data.providers.angel_one.SmartConnect",
        AuthClient,
    )

    settings = AngelOneSettings(
        api_key="test",
        client_code="client",
        mpin="1234",
        totp_secret="JBSWY3DPEHPK3PXP",
    )

    provider = AngelOneProvider(
        settings=settings,
    )

    with pytest.raises(
        RuntimeError,
        match="JWT token",
    ):
        provider.get_websocket_credentials()


def test_missing_feed_token_blocks_authentication(
    monkeypatch,
):
    class AuthClient:
        def __init__(self, api_key):
            pass

        def generateSession(
            self,
            client_code,
            mpin,
            totp,
        ):
            return {
                "status": True,
                "data": {
                    "jwtToken": "jwt-test-token",
                },
            }

    monkeypatch.setattr(
        "app.data.providers.angel_one.SmartConnect",
        AuthClient,
    )

    settings = AngelOneSettings(
        api_key="test",
        client_code="client",
        mpin="1234",
        totp_secret="JBSWY3DPEHPK3PXP",
    )

    provider = AngelOneProvider(
        settings=settings,
    )

    with pytest.raises(
        RuntimeError,
        match="feed token",
    ):
        provider.get_websocket_credentials()