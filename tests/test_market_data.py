import pandas as pd
import pytest

from app.data import market_data
from app.data.providers import yahoo


def make_data(rows=220):
    index = pd.date_range(
        "2025-01-01",
        periods=rows,
        freq="B",
    )

    return pd.DataFrame(
        {
            "Open": [100.0] * rows,
            "High": [105.0] * rows,
            "Low": [95.0] * rows,
            "Close": [102.0] * rows,
            "Volume": [1000] * rows,
        },
        index=index,
    )


def test_build_ticker_nse():

    assert (
        market_data.build_ticker(
            "reliance",
            "nse",
        )
        == "RELIANCE.NS"
    )


def test_build_ticker_bse():

    assert (
        market_data.build_ticker(
            "reliance",
            "bse",
        )
        == "RELIANCE.BO"
    )


def test_invalid_exchange_raises():

    with pytest.raises(
        ValueError,
        match="Exchange must be NSE or BSE",
    ):
        market_data.build_ticker(
            "RELIANCE",
            "XYZ",
        )


def test_empty_symbol_raises():

    with pytest.raises(
        ValueError,
        match="Stock symbol cannot be empty",
    ):
        market_data.build_ticker(
            "",
            "NSE",
        )


def test_get_stock_data_success(
    monkeypatch,
):

    fake_data = make_data()

    def fake_download(
        *args,
        **kwargs,
    ):
        return fake_data

    monkeypatch.setattr(
        yahoo.yf,
        "download",
        fake_download,
    )

    result = (
        market_data.get_stock_data(
            symbol="RELIANCE",
            exchange="NSE",
            period="1y",
        )
    )

    assert len(result) == 220

    assert list(result.columns) == [
        "Open",
        "High",
        "Low",
        "Close",
        "Volume",
    ]


def test_empty_download_raises(
    monkeypatch,
):

    def fake_download(
        *args,
        **kwargs,
    ):
        return pd.DataFrame()

    monkeypatch.setattr(
        yahoo.yf,
        "download",
        fake_download,
    )

    with pytest.raises(
        ValueError,
        match="market data is empty",
    ):
        market_data.get_stock_data(
            symbol="RELIANCE",
            exchange="NSE",
        )


def test_missing_column_raises(
    monkeypatch,
):

    fake_data = make_data()

    fake_data.drop(
        columns=["Volume"],
        inplace=True,
    )

    def fake_download(
        *args,
        **kwargs,
    ):
        return fake_data

    monkeypatch.setattr(
        yahoo.yf,
        "download",
        fake_download,
    )

    with pytest.raises(
        ValueError,
        match="missing OHLCV columns",
    ):
        market_data.get_stock_data(
            symbol="RELIANCE",
            exchange="NSE",
        )


def test_insufficient_rows_raises(
    monkeypatch,
):

    fake_data = make_data(
        rows=100
    )

    def fake_download(
        *args,
        **kwargs,
    ):
        return fake_data

    monkeypatch.setattr(
        yahoo.yf,
        "download",
        fake_download,
    )

    with pytest.raises(
        ValueError,
        match="insufficient historical data",
    ):
        market_data.get_stock_data(
            symbol="RELIANCE",
            exchange="NSE",
            period="1y",
        )


def test_multiindex_columns_flattened(
    monkeypatch,
):

    fake_data = make_data()

    fake_data.columns = pd.MultiIndex.from_tuples(
        [
            ("Open", "RELIANCE.NS"),
            ("High", "RELIANCE.NS"),
            ("Low", "RELIANCE.NS"),
            ("Close", "RELIANCE.NS"),
            ("Volume", "RELIANCE.NS"),
        ]
    )

    def fake_download(
        *args,
        **kwargs,
    ):
        return fake_data

    monkeypatch.setattr(
        yahoo.yf,
        "download",
        fake_download,
    )

    result = (
        market_data.get_stock_data(
            symbol="RELIANCE",
            exchange="NSE",
            period="1y",
        )
    )

    assert list(result.columns) == [
        "Open",
        "High",
        "Low",
        "Close",
        "Volume",
    ]