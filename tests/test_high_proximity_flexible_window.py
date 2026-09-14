import numpy as np
import pandas as pd
import pytest

from app.analysis.relative_strength import (
    calculate_high_proximity,
)


def make_data(rows: int) -> pd.DataFrame:

    close = np.linspace(
        100.0,
        150.0,
        rows,
    )

    return pd.DataFrame({
        "Close": close
    })


def test_252_rows_use_full_window():

    data = make_data(252)

    result = calculate_high_proximity(
        data
    )

    assert result["rows_used"] == 252
    assert result["requested_lookback"] == 252
    assert result["minimum_rows"] == 200


def test_251_rows_are_allowed():

    data = make_data(251)

    result = calculate_high_proximity(
        data
    )

    assert result["rows_used"] == 251
    assert result["current_price"] > 0
    assert result["proximity"] > 0


def test_220_rows_are_allowed():

    data = make_data(220)

    result = calculate_high_proximity(
        data
    )

    assert result["rows_used"] == 220


def test_199_rows_are_rejected():

    data = make_data(199)

    with pytest.raises(
        ValueError,
        match="At least 200 valid rows",
    ):
        calculate_high_proximity(
            data
        )


def test_more_than_252_rows_uses_latest_252():

    data = make_data(300)

    result = calculate_high_proximity(
        data
    )

    assert result["rows_used"] == 252


def test_nan_close_rows_are_ignored():

    data = make_data(205)

    data.loc[
        [0, 1, 2],
        "Close",
    ] = np.nan

    result = calculate_high_proximity(
        data
    )

    assert result["rows_used"] == 202


def test_too_many_nan_rows_are_rejected():

    data = make_data(205)

    data.loc[
        list(range(10)),
        "Close",
    ] = np.nan

    with pytest.raises(
        ValueError,
        match="At least 200 valid rows",
    ):
        calculate_high_proximity(
            data
        )


def test_custom_minimum_rows():

    data = make_data(180)

    result = calculate_high_proximity(
        data,
        lookback=200,
        minimum_rows=150,
    )

    assert result["rows_used"] == 180
    assert result["minimum_rows"] == 150