import pandas as pd
import pytest

from app.config.settings import AngelOneSettings
from app.data.providers.angel_one import AngelOneProvider


class FakeAngelClient:
    def searchScrip(self, exchange, symbol):
        return {
            "status": True,
            "data": [
                {
                    "exchange": exchange,
                    "tradingsymbol": f"{symbol}-EQ",
                    "symboltoken": "2885",
                }
            ],
        }

    def ltpData(self, exchange, tradingsymbol, symboltoken):
        return {
            "status": True,
            "data": {
                "ltp": 2500.50,
            },
        }

    def getCandleData(self, params):
        return {
            "status": True,
            "data": [
                [
                    "2026-09-10T09:15:00+05:30",
                    100,
                    110,
                    95,
                    108,
                    10000,
                ],
                [
                    "2026-09-11T09:15:00+05:30",
                    108,
                    115,
                    105,
                    112,
                    12000,
                ],
            ],
        }


@pytest.fixture
def provider():
    settings = AngelOneSettings(
        api_key="test",
        client_code="client",
        mpin="1234",
        totp_secret="ABCDEFG",
    )

    return AngelOneProvider(
        settings=settings,
        client=FakeAngelClient(),
    )


def test_provider_identity(provider):
    assert provider.name == "ANGEL_ONE"
    assert provider.supports_live_data is True
    assert provider.supports_live_price is True


def test_live_price(provider):
    price = provider.get_live_price("RELIANCE.NS")

    assert price == pytest.approx(2500.50)


def test_get_ohlcv(provider):
    frame = provider.get_ohlcv(
        "RELIANCE.NS",
        period="1mo",
        interval="1d",
    )

    assert isinstance(frame, pd.DataFrame)
    assert list(frame.columns) == [
        "Open",
        "High",
        "Low",
        "Close",
        "Volume",
    ]
    assert len(frame) == 2
    assert frame.iloc[-1]["Close"] == 112


def test_empty_ticker_rejected(provider):
    with pytest.raises(ValueError):
        provider.get_live_price("")


def test_unsupported_interval_rejected(provider):
    with pytest.raises(ValueError):
        provider.get_ohlcv(
            "RELIANCE.NS",
            period="1mo",
            interval="2h",
        )


def test_invalid_ltp_rejected():
    class BadClient(FakeAngelClient):
        def ltpData(self, exchange, tradingsymbol, symboltoken):
            return {
                "status": True,
                "data": {
                    "ltp": -5,
                },
            }

    provider = AngelOneProvider(
        client=BadClient(),
    )

    with pytest.raises(RuntimeError):
        provider.get_live_price("RELIANCE.NS")