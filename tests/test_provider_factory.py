import pytest

from app.data.providers.factory import (
    get_market_data_provider,
)
from app.data.providers.yahoo import (
    YahooProvider,
)


def test_get_yahoo_provider():

    provider = get_market_data_provider(
        "YAHOO"
    )

    assert isinstance(
        provider,
        YahooProvider,
    )


def test_provider_name_is_case_insensitive():

    provider = get_market_data_provider(
        "yahoo"
    )

    assert provider.name == "YAHOO"


def test_unknown_provider_raises():

    with pytest.raises(
        ValueError,
        match="Unsupported market data provider",
    ):
        get_market_data_provider(
            "UNKNOWN"
        )