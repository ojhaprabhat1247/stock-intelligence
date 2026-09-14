import numpy as np
import pandas as pd


REQUIRED_OHLCV_COLUMNS = [
    "Open",
    "High",
    "Low",
    "Close",
    "Volume",
]


MIN_ROWS_BY_PERIOD = {
    "1mo": 15,
    "3mo": 50,
    "6mo": 100,
    "1y": 200,
    "2y": 400,
    "5y": 1000,
}


def normalize_ohlcv(
    data: pd.DataFrame,
    instrument_name: str,
) -> pd.DataFrame:

    if data is None:
        raise ValueError(
            f"{instrument_name}: data is None."
        )

    if not isinstance(
        data,
        pd.DataFrame,
    ):
        raise ValueError(
            f"{instrument_name}: data must "
            "be a DataFrame."
        )

    if data.empty:
        raise ValueError(
            f"{instrument_name}: "
            "market data is empty."
        )

    data = data.copy()

    if isinstance(
        data.columns,
        pd.MultiIndex,
    ):
        data.columns = (
            data.columns
            .get_level_values(0)
        )

    missing_columns = [
        column
        for column
        in REQUIRED_OHLCV_COLUMNS
        if column not in data.columns
    ]

    if missing_columns:
        raise ValueError(
            f"{instrument_name}: "
            "missing OHLCV columns: "
            f"{missing_columns}"
        )

    data = data[
        REQUIRED_OHLCV_COLUMNS
    ].copy()

    for column in REQUIRED_OHLCV_COLUMNS:

        data[column] = (
            pd.to_numeric(
                data[column],
                errors="coerce",
            )
        )

    data.replace(
        [np.inf, -np.inf],
        np.nan,
        inplace=True,
    )

    data.dropna(
        subset=[
            "Open",
            "High",
            "Low",
            "Close",
        ],
        inplace=True,
    )

    if data.empty:
        raise ValueError(
            f"{instrument_name}: "
            "no valid OHLC rows remain."
        )

    if not isinstance(
        data.index,
        pd.DatetimeIndex,
    ):
        raise ValueError(
            f"{instrument_name}: market data "
            "index must be a DatetimeIndex."
        )

    if data.index.has_duplicates:
        data = data[
            ~data.index.duplicated(
                keep="last"
            )
        ]

    data.sort_index(
        inplace=True
    )

    for column in [
        "Open",
        "High",
        "Low",
        "Close",
    ]:

        if (
            data[column] <= 0
        ).any():
            raise ValueError(
                f"{instrument_name}: "
                f"{column} contains "
                "non-positive prices."
            )

    invalid_high = (
        data["High"]
        <
        data[
            [
                "Open",
                "Close",
                "Low",
            ]
        ].max(axis=1)
    )

    if invalid_high.any():
        raise ValueError(
            f"{instrument_name}: "
            "invalid High values detected."
        )

    invalid_low = (
        data["Low"]
        >
        data[
            [
                "Open",
                "Close",
                "High",
            ]
        ].min(axis=1)
    )

    if invalid_low.any():
        raise ValueError(
            f"{instrument_name}: "
            "invalid Low values detected."
        )

    negative_volume = (
        data["Volume"]
        .dropna()
        < 0
    )

    if negative_volume.any():
        raise ValueError(
            f"{instrument_name}: "
            "negative Volume detected."
        )

    return data


def validate_history_length(
    data: pd.DataFrame,
    period: str,
    instrument_name: str,
) -> None:

    required_rows = (
        MIN_ROWS_BY_PERIOD.get(
            period
        )
    )

    if required_rows is None:
        return

    if len(data) < required_rows:
        raise ValueError(
            f"{instrument_name}: "
            "insufficient historical data. "
            f"Expected at least "
            f"{required_rows} rows, "
            f"received {len(data)}."
        )


def validate_latest_timestamp(
    data: pd.DataFrame,
) -> None:

    if data.empty:
        raise ValueError(
            "Cannot validate timestamp "
            "for empty data."
        )

    if not isinstance(
        data.index,
        pd.DatetimeIndex,
    ):
        raise ValueError(
            "Market data index must be "
            "a DatetimeIndex."
        )

    if not (
        data.index
        .is_monotonic_increasing
    ):
        raise ValueError(
            "Market data timestamps "
            "must be ordered."
        )