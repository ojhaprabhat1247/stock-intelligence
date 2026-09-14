from datetime import date


NSE_HOLIDAYS_2026 = {
    date(2026, 1, 15),
    date(2026, 1, 26),
    date(2026, 2, 19),
    date(2026, 3, 3),
    date(2026, 3, 19),
    date(2026, 3, 26),
    date(2026, 3, 31),
    date(2026, 4, 1),
    date(2026, 4, 3),
    date(2026, 4, 14),
    date(2026, 5, 1),
    date(2026, 5, 28),
    date(2026, 6, 26),
    date(2026, 8, 26),
    date(2026, 9, 14),
    date(2026, 10, 2),
    date(2026, 10, 20),
    date(2026, 11, 10),
    date(2026, 11, 24),
    date(2026, 12, 25),
}


def is_exchange_holiday(
    trading_date: date,
    exchange: str = "NSE"
) -> bool:

    exchange = exchange.upper()

    if exchange == "NSE":
        return trading_date in NSE_HOLIDAYS_2026

    raise ValueError(
        f"Holiday calendar not available for {exchange}"
    )


def is_trading_day(
    trading_date: date,
    exchange: str = "NSE"
) -> bool:

    if trading_date.weekday() >= 5:
        return False

    if is_exchange_holiday(trading_date, exchange):
        return False

    return True