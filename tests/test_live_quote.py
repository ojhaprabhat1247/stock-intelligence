from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.data.live_quote import (
    LiveQuote,
    validate_live_quote,
)


IST = ZoneInfo("Asia/Kolkata")


def make_quote(
    *,
    price=100.0,
    exchange_timestamp=None,
    received_at=None,
):

    now = datetime(
        2026,
        9,
        15,
        10,
        30,
        0,
        tzinfo=IST,
    )

    return LiveQuote(
        ticker="AAA",
        price=price,
        exchange_timestamp=(
            exchange_timestamp
            or now
        ),
        received_at=(
            received_at
            or now
        ),
        provider="ANGEL_ONE_WS",
        symbol_token="12345",
    )


def test_fresh_quote_passes():

    quote = make_quote()

    validate_live_quote(
        quote,
        max_age_seconds=15,
    )


def test_recent_quote_passes():

    received = datetime(
        2026,
        9,
        15,
        10,
        30,
        tzinfo=IST,
    )

    quote = make_quote(
        exchange_timestamp=(
            received
            - timedelta(seconds=8)
        ),
        received_at=received,
    )

    validate_live_quote(
        quote,
        max_age_seconds=15,
    )


def test_stale_quote_is_rejected():

    received = datetime(
        2026,
        9,
        15,
        10,
        30,
        tzinfo=IST,
    )

    quote = make_quote(
        exchange_timestamp=(
            received
            - timedelta(seconds=30)
        ),
        received_at=received,
    )

    with pytest.raises(
        ValueError,
        match="stale",
    ):
        validate_live_quote(
            quote,
            max_age_seconds=15,
        )


def test_far_future_quote_is_rejected():

    received = datetime(
        2026,
        9,
        15,
        10,
        30,
        tzinfo=IST,
    )

    quote = make_quote(
        exchange_timestamp=(
            received
            + timedelta(seconds=10)
        ),
        received_at=received,
    )

    with pytest.raises(
        ValueError,
        match="future",
    ):
        validate_live_quote(
            quote,
            max_future_seconds=5,
        )


def test_small_clock_difference_is_allowed():

    received = datetime(
        2026,
        9,
        15,
        10,
        30,
        tzinfo=IST,
    )

    quote = make_quote(
        exchange_timestamp=(
            received
            + timedelta(seconds=3)
        ),
        received_at=received,
    )

    validate_live_quote(
        quote,
        max_future_seconds=5,
    )


@pytest.mark.parametrize(
    "price",
    [
        0,
        -1,
        float("nan"),
        float("inf"),
        float("-inf"),
    ],
)
def test_invalid_price_is_rejected(
    price,
):

    with pytest.raises(
        ValueError,
        match="price",
    ):
        validate_live_quote(
            make_quote(
                price=price
            )
        )


def test_naive_exchange_timestamp_is_rejected():

    quote = make_quote(
        exchange_timestamp=datetime(
            2026,
            9,
            15,
            10,
            30,
        )
    )

    with pytest.raises(
        ValueError,
        match="timezone-aware",
    ):
        validate_live_quote(
            quote
        )


def test_naive_received_timestamp_is_rejected():

    quote = make_quote(
        received_at=datetime(
            2026,
            9,
            15,
            10,
            30,
        )
    )

    with pytest.raises(
        ValueError,
        match="timezone-aware",
    ):
        validate_live_quote(
            quote
        )


def test_empty_ticker_is_rejected():

    quote = LiveQuote(
        ticker="",
        price=100,
        exchange_timestamp=datetime(
            2026,
            9,
            15,
            10,
            30,
            tzinfo=IST,
        ),
        received_at=datetime(
            2026,
            9,
            15,
            10,
            30,
            tzinfo=IST,
        ),
        provider="ANGEL_ONE_WS",
        symbol_token="123",
    )

    with pytest.raises(
        ValueError,
        match="ticker",
    ):
        validate_live_quote(
            quote
        )


def test_empty_symbol_token_is_rejected():

    now = datetime(
        2026,
        9,
        15,
        10,
        30,
        tzinfo=IST,
    )

    quote = LiveQuote(
        ticker="AAA",
        price=100,
        exchange_timestamp=now,
        received_at=now,
        provider="ANGEL_ONE_WS",
        symbol_token="",
    )

    with pytest.raises(
        ValueError,
        match="symbol token",
    ):
        validate_live_quote(
            quote
        )