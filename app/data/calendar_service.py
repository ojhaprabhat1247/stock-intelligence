from datetime import date, timedelta
from typing import Any

from app.data.calendar_cache import (
    load_calendar,
)


SUPPORTED_EXCHANGES = {
    "NSE",
    "BSE",
}

SUPPORTED_SCHEMA_VERSION = 1


def _normalize_exchange(
    exchange: str,
) -> str:

    if not isinstance(
        exchange,
        str,
    ):
        raise ValueError(
            "Exchange must be a string."
        )

    exchange = (
        exchange
        .strip()
        .upper()
    )

    if exchange not in SUPPORTED_EXCHANGES:
        raise ValueError(
            "Exchange must be NSE or BSE."
        )

    return exchange


def get_calendar(
    exchange: str,
    year: int,
) -> dict[str, Any] | None:

    exchange = _normalize_exchange(
        exchange
    )

    calendar = load_calendar(
        exchange
    )

    if calendar is None:
        return None

    if (
        calendar.get(
            "schema_version"
        )
        != SUPPORTED_SCHEMA_VERSION
    ):
        raise ValueError(
            "Unsupported calendar "
            "schema version."
        )

    if (
        calendar.get("exchange")
        != exchange
    ):
        raise ValueError(
            "Calendar exchange mismatch."
        )

    if calendar.get("year") != year:
        return None

    if (
        calendar.get("market")
        != "EQUITY"
    ):
        raise ValueError(
            "Invalid calendar market type."
        )

    if (
        calendar.get(
            "verification_status"
        )
        != "VERIFIED"
    ):
        raise ValueError(
            "Calendar data is not verified."
        )

    if not calendar.get(
        "verified_at"
    ):
        raise ValueError(
            "Verified calendar is missing "
            "verified_at timestamp."
        )

    if not isinstance(
        calendar.get("holidays"),
        list,
    ):
        raise ValueError(
            "Invalid holidays data."
        )

    if not isinstance(
        calendar.get(
            "special_sessions"
        ),
        list,
    ):
        raise ValueError(
            "Invalid special sessions data."
        )

    return calendar


def _require_calendar(
    exchange: str,
    year: int,
) -> dict[str, Any]:

    calendar = get_calendar(
        exchange,
        year,
    )

    if calendar is None:
        raise ValueError(
            f"No verified {exchange} calendar "
            f"available for {year}."
        )

    return calendar


def is_holiday(
    trading_date: date,
    exchange: str,
) -> bool:

    calendar = _require_calendar(
        exchange,
        trading_date.year,
    )

    holiday_dates = {
        item["date"]
        if isinstance(item, dict)
        else item
        for item in calendar[
            "holidays"
        ]
    }

    return (
        trading_date.isoformat()
        in holiday_dates
    )


def get_special_session(
    trading_date: date,
    exchange: str,
) -> dict[str, Any] | None:

    calendar = _require_calendar(
        exchange,
        trading_date.year,
    )

    target = (
        trading_date.isoformat()
    )

    for session in calendar[
        "special_sessions"
    ]:

        if not isinstance(
            session,
            dict,
        ):
            continue

        if session.get(
            "date"
        ) == target:
            return session

    return None


def is_special_session(
    trading_date: date,
    exchange: str,
) -> bool:

    return (
        get_special_session(
            trading_date,
            exchange,
        )
        is not None
    )


def is_trading_day(
    trading_date: date,
    exchange: str,
) -> bool:

    # Explicit special exchange session
    # overrides normal weekend/holiday rules.
    if is_special_session(
        trading_date,
        exchange,
    ):
        return True

    if trading_date.weekday() >= 5:
        return False

    if is_holiday(
        trading_date,
        exchange,
    ):
        return False

    return True


def get_previous_trading_day(
    trading_date: date,
    exchange: str,
) -> date:

    check_date = (
        trading_date
        - timedelta(days=1)
    )

    while not is_trading_day(
        check_date,
        exchange,
    ):
        check_date -= timedelta(
            days=1
        )

    return check_date


def get_next_trading_day(
    trading_date: date,
    exchange: str,
) -> date:

    check_date = (
        trading_date
        + timedelta(days=1)
    )

    while not is_trading_day(
        check_date,
        exchange,
    ):
        check_date += timedelta(
            days=1
        )

    return check_date


def get_or_update_calendar(
    exchange: str,
    year: int,
):

    exchange = _normalize_exchange(
        exchange
    )

    try:
        calendar = get_calendar(
            exchange,
            year,
        )

        if calendar is not None:
            return calendar

    except ValueError:
        # Invalid/unverified calendar
        # must never be silently trusted.
        raise

    # Production:
    # authorized exchange/calendar provider
    # will be used here later.
    raise ValueError(
        f"No verified {exchange} calendar "
        f"available for {year}. "
        "Calendar update required."
    )