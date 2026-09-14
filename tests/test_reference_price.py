import pandas as pd
import pytest

from app.data.reference_price import (
    get_reference_price,
)


def make_daily_data(
    close: float = 1250.0,
) -> pd.DataFrame:

    return pd.DataFrame({
        "Close": [close]
    })


def test_open_market_uses_live_price():

    data = make_daily_data(
        close=1250.0
    )

    result = get_reference_price(
        daily_data=data,
        market_session="OPEN",
        live_price=1265.5,
    )

    assert result["price"] == 1265.5
    assert result["source"] == "LIVE_PRICE"
    assert result["last_close"] == 1250.0
    assert result["market_session"] == "OPEN"


def test_closed_market_uses_last_close():

    data = make_daily_data(
        close=1250.0
    )

    result = get_reference_price(
        daily_data=data,
        market_session="CLOSED",
    )

    assert result["price"] == 1250.0
    assert result["source"] == "LAST_CLOSE"
    assert result["last_close"] == 1250.0


def test_weekend_uses_last_close():

    data = make_daily_data(
        close=1250.0
    )

    result = get_reference_price(
        daily_data=data,
        market_session="CLOSED_WEEKEND",
    )

    assert result["price"] == 1250.0
    assert result["source"] == "LAST_CLOSE"


def test_open_market_without_live_price_raises():

    data = make_daily_data(
        close=1250.0
    )

    with pytest.raises(
        ValueError,
        match="Live price is required",
    ):
        get_reference_price(
            daily_data=data,
            market_session="OPEN",
        )


def test_invalid_live_price_raises():

    data = make_daily_data(
        close=1250.0
    )

    with pytest.raises(
        ValueError,
        match="Live price must be positive",
    ):
        get_reference_price(
            daily_data=data,
            market_session="OPEN",
            live_price=0,
        )


def test_empty_data_raises():

    data = pd.DataFrame()

    with pytest.raises(
        ValueError,
        match="Daily market data is empty",
    ):
        get_reference_price(
            daily_data=data,
            market_session="CLOSED",
        )


def test_missing_close_column_raises():

    data = pd.DataFrame({
        "Open": [100.0]
    })

    with pytest.raises(
        ValueError,
        match="Close column is required",
    ):
        get_reference_price(
            daily_data=data,
            market_session="CLOSED",
        )


def test_invalid_last_close_raises():

    data = make_daily_data(
        close=0.0
    )

    with pytest.raises(
        ValueError,
        match="Last closing price must be positive",
    ):
        get_reference_price(
            daily_data=data,
            market_session="CLOSED",
        )