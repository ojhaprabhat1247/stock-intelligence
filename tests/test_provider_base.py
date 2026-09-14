import pytest

from app.data.providers.base import MarketDataProvider


def test_market_data_provider_cannot_be_created_directly():

    with pytest.raises(TypeError):
        MarketDataProvider()