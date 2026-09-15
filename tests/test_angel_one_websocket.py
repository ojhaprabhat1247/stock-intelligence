from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.data.providers.angel_one_websocket import (
    AngelOneWebSocketProvider,
)


IST = ZoneInfo("Asia/Kolkata")


class FakeRestProvider:

    def __init__(self):
        self._client = object()

    def _resolve_symbol(self, ticker):
        return (
            "NSE",
            "AAA-EQ",
            "12345",
        )


def make_provider():
    return AngelOneWebSocketProvider(
        settings=object(),
        rest_provider=FakeRestProvider(),
    )


def mark_connected(provider):
    """
    Unit-test helper.

    We are testing quote validation/storage here,
    not making a real network connection.
    """
    provider._connected = True


def test_provider_identity():
    provider = make_provider()

    assert provider.name == "ANGEL_ONE_WS"
    assert provider.supports_verified_live_quote is True


def test_price_scaling():
    price = (
        AngelOneWebSocketProvider
        ._parse_price(125750)
    )

    assert price == 1257.50


def test_invalid_price_rejected():
    with pytest.raises(
        ValueError,
        match="price",
    ):
        (
            AngelOneWebSocketProvider
            ._parse_price(0)
        )


def test_exchange_timestamp_conversion():
    dt = datetime(
        2026,
        9,
        15,
        10,
        30,
        tzinfo=IST,
    )

    milliseconds = int(
        dt.timestamp() * 1000
    )

    parsed = (
        AngelOneWebSocketProvider
        ._parse_exchange_timestamp(
            milliseconds
        )
    )

    assert parsed == dt


def test_invalid_timestamp_rejected():
    with pytest.raises(
        ValueError,
        match="timestamp",
    ):
        (
            AngelOneWebSocketProvider
            ._parse_exchange_timestamp(0)
        )


def test_subscribe_maps_token():

    class FakeSocket:

        def __init__(self):
            self.calls = []

        def subscribe(
            self,
            correlation_id,
            mode,
            token_list,
        ):
            self.calls.append(
                (
                    correlation_id,
                    mode,
                    token_list,
                )
            )

    provider = make_provider()
    socket = FakeSocket()

    provider._socket = socket

    token = provider.subscribe(
        "AAA.NS"
    )

    assert token == "12345"

    assert (
        provider._token_to_ticker[
            "12345"
        ]
        == "AAA.NS"
    )

    assert (
        provider._ticker_to_token[
            "AAA.NS"
        ]
        == "12345"
    )

    assert len(socket.calls) == 1


def test_fresh_tick_is_stored():
    provider = make_provider()
    mark_connected(provider)

    provider._token_to_ticker[
        "12345"
    ] = "AAA.NS"

    now = datetime.now(IST)

    provider._on_data(
        None,
        {
            "token": "12345",
            "exchange_timestamp": int(
                now.timestamp() * 1000
            ),
            "last_traded_price": 125750,
        },
    )

    quote = provider.get_latest_quote(
        "AAA.NS"
    )

    assert quote.price == 1257.50
    assert quote.symbol_token == "12345"
    assert quote.provider == "ANGEL_ONE_WS"


def test_stale_tick_not_stored():
    provider = make_provider()
    mark_connected(provider)

    provider._token_to_ticker[
        "12345"
    ] = "AAA.NS"

    stale = (
        datetime.now(IST)
        - timedelta(seconds=60)
    )

    provider._on_data(
        None,
        {
            "token": "12345",
            "exchange_timestamp": int(
                stale.timestamp() * 1000
            ),
            "last_traded_price": 125750,
        },
    )

    with pytest.raises(
        RuntimeError,
        match="No verified live quote",
    ):
        provider.get_latest_quote(
            "AAA.NS"
        )

    assert provider.last_error is not None


def test_unknown_token_is_ignored():
    provider = make_provider()
    mark_connected(provider)

    now = datetime.now(IST)

    provider._on_data(
        None,
        {
            "token": "99999",
            "exchange_timestamp": int(
                now.timestamp() * 1000
            ),
            "last_traded_price": 125750,
        },
    )

    assert provider._latest_quotes == {}


def test_older_tick_does_not_replace_newer_tick():
    provider = make_provider()
    mark_connected(provider)

    provider._token_to_ticker[
        "12345"
    ] = "AAA.NS"

    now = datetime.now(IST)

    provider._on_data(
        None,
        {
            "token": "12345",
            "exchange_timestamp": int(
                now.timestamp() * 1000
            ),
            "last_traded_price": 125750,
        },
    )

    provider._on_data(
        None,
        {
            "token": "12345",
            "exchange_timestamp": int(
                (
                    now
                    - timedelta(seconds=2)
                ).timestamp()
                * 1000
            ),
            "last_traded_price": 120000,
        },
    )

    quote = provider.get_latest_quote(
        "AAA.NS"
    )

    assert quote.price == 1257.50


def test_malformed_message_records_error():
    provider = make_provider()
    mark_connected(provider)

    provider._on_data(
        None,
        {
            "bad": "message"
        },
    )

    assert provider.last_error is not None


def test_disconnected_feed_blocks_quote_read():
    provider = make_provider()

    provider._token_to_ticker[
        "12345"
    ] = "AAA.NS"

    now = datetime.now(IST)

    # Tick can arrive during a connection transition,
    # but disconnected feed must still fail closed.
    provider._on_data(
        None,
        {
            "token": "12345",
            "exchange_timestamp": int(
                now.timestamp() * 1000
            ),
            "last_traded_price": 125750,
        },
    )

    provider._connected = False

    with pytest.raises(
        RuntimeError,
        match="disconnected",
    ):
        provider.get_latest_quote(
            "AAA.NS"
        )


def test_quote_is_revalidated_at_read_time():
    base_time = datetime(
        2026,
        9,
        15,
        10,
        30,
        0,
        tzinfo=IST,
    )

    current = [base_time]

    provider = AngelOneWebSocketProvider(
        settings=object(),
        rest_provider=FakeRestProvider(),
        max_quote_age_seconds=15,
        now_fn=lambda: current[0],
    )

    mark_connected(provider)

    provider._token_to_ticker[
        "12345"
    ] = "AAA.NS"

    provider._on_data(
        None,
        {
            "token": "12345",
            "exchange_timestamp": int(
                base_time.timestamp() * 1000
            ),
            "last_traded_price": 125750,
        },
    )

    # Initially fresh.
    quote = provider.get_latest_quote(
        "AAA.NS"
    )

    assert quote.price == 1257.50

    # No new tick for 20 seconds.
    current[0] = (
        base_time
        + timedelta(seconds=20)
    )

    with pytest.raises(
        ValueError,
        match="stale",
    ):
        provider.get_latest_quote(
            "AAA.NS"
        )


def test_has_fresh_quote_false_when_disconnected():
    provider = make_provider()

    assert (
        provider.has_fresh_quote(
            "AAA.NS"
        )
        is False
    )


def test_unsubscribe_removes_quote_and_mapping():

    class FakeSocket:

        def __init__(self):
            self.calls = []

        def unsubscribe(
            self,
            correlation_id,
            mode,
            token_list,
        ):
            self.calls.append(
                (
                    correlation_id,
                    mode,
                    token_list,
                )
            )

    provider = make_provider()
    mark_connected(provider)

    provider._socket = FakeSocket()

    provider._ticker_to_token[
        "AAA.NS"
    ] = "12345"

    provider._token_to_ticker[
        "12345"
    ] = "AAA.NS"

    now = datetime.now(IST)

    provider._latest_quotes[
        "AAA.NS"
    ] = None

    provider.unsubscribe(
        "AAA.NS"
    )

    assert (
        "AAA.NS"
        not in provider._ticker_to_token
    )

    assert (
        "12345"
        not in provider._token_to_ticker
    )

    assert (
        "AAA.NS"
        not in provider._latest_quotes
    )

    assert len(
        provider._socket.calls
    ) == 1