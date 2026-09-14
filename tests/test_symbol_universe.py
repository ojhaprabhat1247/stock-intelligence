import pytest

from app.data.symbol_universe import (
    get_stock_config,
    get_all_symbols,
)


def test_reliance_config():

    config = get_stock_config(
        "RELIANCE"
    )

    assert config[
        "symbol"
    ] == "RELIANCE"

    assert config[
        "exchange"
    ] == "NSE"

    assert config[
        "sector"
    ] == "ENERGY"

    assert config[
        "market_benchmark"
    ] == "^NSEI"

    assert config[
        "sector_benchmark"
    ] == "^CNXENERGY"


def test_symbol_is_normalized():

    config = get_stock_config(
        "  tcs  "
    )

    assert config[
        "symbol"
    ] == "TCS"

    assert config[
        "sector"
    ] == "IT"


def test_unknown_symbol_raises():

    with pytest.raises(
        ValueError
    ):
        get_stock_config(
            "UNKNOWN"
        )


def test_empty_symbol_raises():

    with pytest.raises(
        ValueError
    ):
        get_stock_config(
            ""
        )


def test_all_symbols_contains_expected_stocks():

    symbols = get_all_symbols()

    assert "RELIANCE" in symbols
    assert "TCS" in symbols
    assert "HDFCBANK" in symbols

    assert len(symbols) == 10