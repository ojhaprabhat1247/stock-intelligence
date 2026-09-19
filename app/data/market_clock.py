from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from app.data.calendar_service import (
    get_previous_trading_day,
    get_special_session,
    is_holiday,
    is_trading_day,
)


IST = ZoneInfo("Asia/Kolkata")

PRE_OPEN_START = time(9, 0)
REGULAR_OPEN = time(9, 15)
REGULAR_CLOSE = time(15, 30)


INTRADAY_INTERVAL_MINUTES = {
    "1m": 1,
    "3m": 3,
    "5m": 5,
    "10m": 10,
    "15m": 15,
    "30m": 30,
    "1h": 60,
}


def get_india_time() -> datetime:
    return datetime.now(IST)


def _ensure_ist(
    current_time: datetime,
) -> datetime:

    if current_time.tzinfo is None:
        return current_time.replace(
            tzinfo=IST
        )

    return current_time.astimezone(
        IST
    )


def _parse_session_time(
    value,
) -> time | None:

    if value is None:
        return None

    if not isinstance(value, str):
        raise ValueError(
            "Special session time must be "
            "a string or null."
        )

    value = value.strip()

    if not value:
        return None

    for format_string in (
        "%H:%M",
        "%H:%M:%S",
    ):

        try:
            return datetime.strptime(
                value,
                format_string,
            ).time()

        except ValueError:
            continue

    raise ValueError(
        "Invalid special session time: "
        f"{value}"
    )


def is_weekend(
    current_time: datetime,
) -> bool:

    return current_time.weekday() >= 5


def get_market_session(
    current_time: datetime | None = None,
    exchange: str = "NSE",
) -> str:

    if current_time is None:
        current_time = get_india_time()

    current_time = _ensure_ist(
        current_time
    )

    today = current_time.date()

    special_session = get_special_session(
        today,
        exchange,
    )

    if special_session is not None:

        open_time = _parse_session_time(
            special_session.get(
                "open_time"
            )
        )

        close_time = _parse_session_time(
            special_session.get(
                "close_time"
            )
        )

        if (
            open_time is None
            or close_time is None
        ):
            return (
                "SPECIAL_SESSION_UNSCHEDULED"
            )

        current_clock = (
            current_time.time()
            .replace(tzinfo=None)
        )

        if current_clock < open_time:
            return "SPECIAL_PRE_OPEN"

        if (
            open_time
            <= current_clock
            <= close_time
        ):
            return "SPECIAL_OPEN"

        return "SPECIAL_CLOSED"

    if is_holiday(
        today,
        exchange,
    ):
        return "CLOSED_HOLIDAY"

    if is_weekend(
        current_time
    ):
        return "CLOSED_WEEKEND"

    current_clock = (
        current_time.time()
        .replace(tzinfo=None)
    )

    if current_clock < PRE_OPEN_START:
        return "CLOSED"

    if (
        PRE_OPEN_START
        <= current_clock
        < REGULAR_OPEN
    ):
        return "PRE_OPEN"

    if (
        REGULAR_OPEN
        <= current_clock
        <= REGULAR_CLOSE
    ):
        return "OPEN"

    return "CLOSED"


def is_market_open(
    current_time: datetime | None = None,
    exchange: str = "NSE",
) -> bool:

    return get_market_session(
        current_time=current_time,
        exchange=exchange,
    ) in {
        "OPEN",
        "SPECIAL_OPEN",
    }


def get_expected_trading_date(
    exchange: str,
    current_time: datetime | None = None,
):

    if current_time is None:
        current_time = get_india_time()

    current_time = _ensure_ist(
        current_time
    )

    today = current_time.date()

    special_session = get_special_session(
        today,
        exchange,
    )

    if special_session is not None:

        close_time = _parse_session_time(
            special_session.get(
                "close_time"
            )
        )

        if close_time is None:
            raise ValueError(
                "SPECIAL SESSION SCHEDULE "
                "UNAVAILABLE: Cannot determine "
                "the latest completed trading "
                f"date for {today}."
            )

        current_clock = (
            current_time.time()
            .replace(tzinfo=None)
        )

        if current_clock > close_time:
            return today

        return get_previous_trading_day(
            today,
            exchange,
        )

    if (
        is_trading_day(
            today,
            exchange,
        )
        and (
            current_time.time()
            .replace(tzinfo=None)
            > REGULAR_CLOSE
        )
    ):
        return today

    return get_previous_trading_day(
        today,
        exchange,
    )


def validate_daily_data_freshness(
    latest_data_date,
    exchange: str,
    current_time: datetime | None = None,
) -> None:

    expected_date = (
        get_expected_trading_date(
            exchange=exchange,
            current_time=current_time,
        )
    )

    timestamp = pd.Timestamp(
        latest_data_date
    )

    actual_date = timestamp.date()

    if actual_date < expected_date:
        raise ValueError(
            "STALE MARKET DATA: "
            f"Expected latest completed candle "
            f"for {expected_date}, but data "
            f"ends at {actual_date}. "
            "Analysis blocked."
        )

    if actual_date > expected_date:
        raise ValueError(
            "UNEXPECTED MARKET DATA DATE: "
            f"Expected {expected_date}, "
            f"but received {actual_date}. "
            "Analysis blocked."
        )


def _timestamp_to_ist(
    value,
) -> datetime:

    timestamp = pd.Timestamp(
        value
    )

    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize(
            IST
        )

    else:
        timestamp = timestamp.tz_convert(
            IST
        )

    return timestamp.to_pydatetime()


def validate_intraday_data_freshness(
    latest_data_timestamp,
    exchange: str,
    interval: str,
    current_time: datetime | None = None,
) -> None:

    if interval not in (
        INTRADAY_INTERVAL_MINUTES
    ):
        raise ValueError(
            "Unsupported intraday interval: "
            f"{interval}"
        )

    if current_time is None:
        current_time = get_india_time()

    current_time = _ensure_ist(
        current_time
    )

    session = get_market_session(
        current_time=current_time,
        exchange=exchange,
    )

    if session not in {
        "OPEN",
        "SPECIAL_OPEN",
    }:
        raise ValueError(
            "INTRADAY LIVE DATA REQUIRES "
            "AN OPEN MARKET SESSION."
        )

    latest_time = _timestamp_to_ist(
        latest_data_timestamp
    )

    if latest_time > (
        current_time
        + timedelta(seconds=5)
    ):
        raise ValueError(
            "UNEXPECTED MARKET DATA "
            "TIMESTAMP: latest intraday "
            "timestamp is in the future."
        )

    interval_minutes = (
        INTRADAY_INTERVAL_MINUTES[
            interval
        ]
    )

    special = get_special_session(latest_time.date(), exchange)
    session_close = _parse_session_time(special.get("close_time")) if special else REGULAR_CLOSE
    if session_close is None:
        raise ValueError("Special session closing time unavailable")
    closing_bound = datetime.combine(latest_time.date(), session_close, tzinfo=IST)
    if min(latest_time + timedelta(minutes=interval_minutes), closing_bound) > current_time:
        raise ValueError("INCOMPLETE INTRADAY CANDLE: closing time is after evaluation.")

    # Allow one completed interval plus
    # a small delivery tolerance.
    max_age = timedelta(
        minutes=interval_minutes,
        seconds=30,
    )

    age = (
        current_time
        - latest_time
    )

    if age > max_age:
        raise ValueError(
            "STALE INTRADAY MARKET DATA: "
            f"{interval} data is "
            f"{age.total_seconds():.0f} "
            "seconds old. "
            "Analysis blocked."
        )
