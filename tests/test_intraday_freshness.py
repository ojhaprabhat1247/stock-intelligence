from datetime import datetime

import pandas as pd
import pytest

from app.data.market_clock import (
    validate_intraday_data_freshness,
)


def current_time():

    return datetime(
        2026,
        9,
        15,
        10,
        30,
    )


@pytest.mark.parametrize(
    "interval,latest",
    [
        (
            "1m",
            "2026-09-15 10:29:00",
        ),
        (
            "5m",
            "2026-09-15 10:25:00",
        ),
        (
            "15m",
            "2026-09-15 10:15:00",
        ),
        (
            "30m",
            "2026-09-15 10:00:00",
        ),
        (
            "1h",
            "2026-09-15 09:30:00",
        ),
    ],
)
def test_valid_intraday_timestamp(
    interval,
    latest,
):

    validate_intraday_data_freshness(
        latest_data_timestamp=(
            pd.Timestamp(latest)
        ),
        exchange="NSE",
        interval=interval,
        current_time=current_time(),
    )


def test_stale_intraday_rejected():

    with pytest.raises(
        ValueError,
        match=(
            "STALE INTRADAY MARKET DATA"
        ),
    ):
        validate_intraday_data_freshness(
            latest_data_timestamp=(
                pd.Timestamp(
                    "2026-09-15 10:20:00"
                )
            ),
            exchange="NSE",
            interval="1m",
            current_time=current_time(),
        )


def test_future_intraday_rejected():

    with pytest.raises(
        ValueError,
        match=(
            "UNEXPECTED MARKET DATA TIMESTAMP"
        ),
    ):
        validate_intraday_data_freshness(
            latest_data_timestamp=(
                pd.Timestamp(
                    "2026-09-15 10:31:00"
                )
            ),
            exchange="NSE",
            interval="1m",
            current_time=current_time(),
        )


def test_unsupported_interval_rejected():

    with pytest.raises(
        ValueError,
        match=(
            "Unsupported intraday interval"
        ),
    ):
        validate_intraday_data_freshness(
            latest_data_timestamp=(
                pd.Timestamp(
                    "2026-09-15 10:29:00"
                )
            ),
            exchange="NSE",
            interval="2m",
            current_time=current_time(),
        )


def test_intraday_requires_open_market():

    with pytest.raises(
        ValueError,
        match=(
            "INTRADAY LIVE DATA REQUIRES"
        ),
    ):
        validate_intraday_data_freshness(
            latest_data_timestamp=(
                pd.Timestamp(
                    "2026-09-15 15:29:00"
                )
            ),
            exchange="NSE",
            interval="1m",
            current_time=datetime(
                2026,
                9,
                15,
                16,
                0,
            ),
        )