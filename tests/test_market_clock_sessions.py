from datetime import datetime

import pytest

from app.data.market_clock import (
    get_expected_trading_date,
    get_market_session,
    is_market_open,
)


def test_normal_market_open():

    current_time = datetime(
        2026,
        9,
        15,
        10,
        30,
    )

    assert (
        get_market_session(
            current_time,
            "NSE",
        )
        == "OPEN"
    )

    assert (
        is_market_open(
            current_time,
            "NSE",
        )
        is True
    )


def test_verified_holiday_is_closed():

    # 14 Sep 2026 is present
    # in our verified NSE calendar.
    current_time = datetime(
        2026,
        9,
        14,
        10,
        30,
    )

    assert (
        get_market_session(
            current_time,
            "NSE",
        )
        == "CLOSED_HOLIDAY"
    )


def test_weekend_is_closed():

    current_time = datetime(
        2026,
        9,
        13,
        10,
        30,
    )

    assert (
        get_market_session(
            current_time,
            "NSE",
        )
        == "CLOSED_WEEKEND"
    )


def test_muhurat_without_schedule_is_not_guessed_open():

    current_time = datetime(
        2026,
        11,
        8,
        18,
        0,
    )

    assert (
        get_market_session(
            current_time,
            "NSE",
        )
        == "SPECIAL_SESSION_UNSCHEDULED"
    )


def test_expected_date_on_holiday():

    current_time = datetime(
        2026,
        9,
        14,
        12,
        0,
    )

    result = (
        get_expected_trading_date(
            "NSE",
            current_time,
        )
    )

    assert (
        result.isoformat()
        == "2026-09-11"
    )


def test_unscheduled_special_session_blocks_expected_date():

    current_time = datetime(
        2026,
        11,
        8,
        18,
        0,
    )

    with pytest.raises(
        ValueError,
        match=(
            "SPECIAL SESSION SCHEDULE "
            "UNAVAILABLE"
        ),
    ):
        get_expected_trading_date(
            "NSE",
            current_time,
        )