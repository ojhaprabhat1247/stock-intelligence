import pandas as pd

from app.data.data_quality import (
    normalize_ohlcv,
    validate_history_length,
    validate_latest_timestamp,
)
from app.data.providers.factory import (
    get_market_data_provider,
)


def build_ticker(
    symbol: str,
    exchange: str,
) -> str:

    if not isinstance(
        symbol,
        str,
    ):
        raise ValueError(
            "Stock symbol must be a string."
        )

    if not isinstance(
        exchange,
        str,
    ):
        raise ValueError(
            "Exchange must be a string."
        )

    symbol = (
        symbol
        .strip()
        .upper()
    )

    exchange = (
        exchange
        .strip()
        .upper()
    )

    if not symbol:
        raise ValueError(
            "Stock symbol cannot be empty."
        )

    if exchange == "NSE":
        return f"{symbol}.NS"

    if exchange == "BSE":
        return f"{symbol}.BO"

    raise ValueError(
        "Exchange must be NSE or BSE."
    )


def validate_market_data(
    data: pd.DataFrame,
    period: str,
) -> None:

    validate_history_length(
        data=data,
        period=period,
        instrument_name="STOCK",
    )

    validate_latest_timestamp(
        data=data,
    )


def get_stock_data(
    symbol: str,
    exchange: str,
    period: str = "1y",
    interval: str = "1d",
    provider: str = "YAHOO",
) -> pd.DataFrame:

    ticker = build_ticker(
        symbol=symbol,
        exchange=exchange,
    )

    data_provider = (
        get_market_data_provider(
            provider
        )
    )

    raw_data = (
        data_provider
        .get_stock_data(
            ticker=ticker,
            period=period,
            interval=interval,
        )
    )

    data = normalize_ohlcv(
        data=raw_data,
        instrument_name=ticker,
    )

    validate_market_data(
        data=data,
        period=period,
    )

    return data