import pandas as pd

from app.data.data_quality import (
    normalize_ohlcv,
    validate_history_length,
    validate_latest_timestamp,
)
from app.data.providers.factory import (
    get_market_data_provider,
)


def validate_benchmark_data(
    data: pd.DataFrame,
    period: str,
) -> None:

    validate_history_length(
        data=data,
        period=period,
        instrument_name="BENCHMARK",
    )

    validate_latest_timestamp(
        data=data,
    )


def get_benchmark_data(
    ticker: str,
    period: str = "1y",
    interval: str = "1d",
    provider: str = "YAHOO",
) -> pd.DataFrame:

    if not isinstance(
        ticker,
        str,
    ):
        raise ValueError(
            "Benchmark ticker must be a string."
        )

    ticker = ticker.strip()

    if not ticker:
        raise ValueError(
            "Benchmark ticker cannot be empty."
        )

    data_provider = (
        get_market_data_provider(
            provider
        )
    )

    raw_data = (
        data_provider
        .get_benchmark_data(
            ticker=ticker,
            period=period,
            interval=interval,
        )
    )

    data = normalize_ohlcv(
        data=raw_data,
        instrument_name=ticker,
    )

    validate_benchmark_data(
        data=data,
        period=period,
    )

    return data