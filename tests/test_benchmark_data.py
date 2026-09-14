import pandas as pd
import pytest

import app.data.benchmark_data as benchmark_data
from app.data.providers import yahoo

def make_valid_data(
    rows: int = 252,
) -> pd.DataFrame:

    index = pd.date_range(
        "2025-01-01",
        periods=rows,
        freq="D",
    )

    return pd.DataFrame({
        "Open": [100.0] * rows,
        "High": [102.0] * rows,
        "Low": [99.0] * rows,
        "Close": [101.0] * rows,
        "Volume": [100000] * rows,
    }, index=index)


def test_get_benchmark_data_success(
    monkeypatch,
):

    fake_data = make_valid_data()

    monkeypatch.setattr(
        yahoo.yf,
        "download",
        lambda *args, **kwargs: (
            fake_data.copy()
        ),
    )

    result = (
        benchmark_data
        .get_benchmark_data(
            "^NSEI",
            period="1y",
        )
    )

    assert len(result) == 252

    assert list(
        result.columns
    ) == [
        "Open",
        "High",
        "Low",
        "Close",
        "Volume",
    ]


def test_empty_ticker_raises():

    with pytest.raises(
        ValueError
    ):
        benchmark_data.get_benchmark_data(
            ""
        )


def test_empty_download_raises(
    monkeypatch,
):

    monkeypatch.setattr(
        yahoo.yf,
        "download",
        lambda *args, **kwargs: (
            pd.DataFrame()
        ),
    )

    with pytest.raises(
        ValueError
    ):
        benchmark_data.get_benchmark_data(
            "^NSEI"
        )


def test_missing_column_raises(
    monkeypatch,
):

    fake_data = (
        make_valid_data()
        .drop(
            columns=["Volume"]
        )
    )

    monkeypatch.setattr(
        yahoo.yf,
        "download",
        lambda *args, **kwargs: (
            fake_data.copy()
        ),
    )

    with pytest.raises(
        ValueError
    ):
        benchmark_data.get_benchmark_data(
            "^NSEI"
        )


def test_insufficient_rows_raises(
    monkeypatch,
):

    fake_data = make_valid_data(
        rows=100
    )

    monkeypatch.setattr(
        yahoo.yf,
        "download",
        lambda *args, **kwargs: (
            fake_data.copy()
        ),
    )

    with pytest.raises(
        ValueError
    ):
        benchmark_data.get_benchmark_data(
            "^NSEI",
            period="1y",
        )


def test_multiindex_columns_are_flattened(
    monkeypatch,
):

    fake_data = make_valid_data()

    fake_data.columns = pd.MultiIndex.from_tuples([
        ("Open", "^NSEI"),
        ("High", "^NSEI"),
        ("Low", "^NSEI"),
        ("Close", "^NSEI"),
        ("Volume", "^NSEI"),
    ])

    monkeypatch.setattr(
        yahoo.yf,
        "download",
        lambda *args, **kwargs: (
            fake_data.copy()
        ),
    )

    result = (
        benchmark_data
        .get_benchmark_data(
            "^NSEI"
        )
    )

    assert list(
        result.columns
    ) == [
        "Open",
        "High",
        "Low",
        "Close",
        "Volume",
    ]