import pandas as pd

from app.data.data_errors import (
    DataAlignmentError,
)
from app.data.data_quality import (
    validate_history_length,
)


def _prepare_index(
    data: pd.DataFrame,
    interval: str,
    data_name: str,
) -> pd.DataFrame:

    if data is None or data.empty:
        raise DataAlignmentError(
            f"{data_name}: data is empty."
        )

    if not isinstance(
        data.index,
        pd.DatetimeIndex,
    ):
        raise DataAlignmentError(
            f"{data_name}: index must be "
            "a DatetimeIndex."
        )

    result = data.copy()

    index = pd.DatetimeIndex(
        result.index
    )

    # Daily candles should align by trading date,
    # not provider-specific timezone representation.
    if interval == "1d":

        if index.tz is not None:
            index = (
                index
                .tz_convert("Asia/Kolkata")
                .tz_localize(None)
            )

        index = index.normalize()

    else:

        # Intraday:
        # timezone-aware timestamps are converted
        # to UTC and made timezone-naive so different
        # providers can be compared consistently.
        if index.tz is not None:
            index = (
                index
                .tz_convert("UTC")
                .tz_localize(None)
            )

    result.index = index

    if result.index.has_duplicates:
        result = result[
            ~result.index.duplicated(
                keep="last"
            )
        ]

    result.sort_index(
        inplace=True
    )

    return result


def align_scan_data(
    stock_data: pd.DataFrame,
    market_data: pd.DataFrame,
    sector_data: pd.DataFrame,
    period: str,
    interval: str,
) -> tuple[
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
]:

    stock = _prepare_index(
        stock_data,
        interval,
        "STOCK_DATA",
    )

    market = _prepare_index(
        market_data,
        interval,
        "MARKET_BENCHMARK",
    )

    sector = _prepare_index(
        sector_data,
        interval,
        "SECTOR_BENCHMARK",
    )

    common_index = (
        stock.index
        .intersection(
            market.index
        )
        .intersection(
            sector.index
        )
        .sort_values()
    )

    if len(common_index) == 0:
        raise DataAlignmentError(
            "No common timestamps exist between "
            "stock, market benchmark and "
            "sector benchmark."
        )

    aligned_stock = (
        stock
        .loc[common_index]
        .copy()
    )

    aligned_market = (
        market
        .loc[common_index]
        .copy()
    )

    aligned_sector = (
        sector
        .loc[common_index]
        .copy()
    )

    try:
        validate_history_length(
            data=aligned_stock,
            period=period,
            instrument_name="ALIGNED_DATA",
        )

    except ValueError as error:
        raise DataAlignmentError(
            str(error)
        ) from error

    return (
        aligned_stock,
        aligned_market,
        aligned_sector,
    )