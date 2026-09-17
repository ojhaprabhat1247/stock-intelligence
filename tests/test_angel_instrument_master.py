import pytest

from app.data.providers.angel_instrument_master import (
    AngelInstrumentMaster,
    AngelInstrumentMasterError,
)


class FakeResponse:
    def __init__(
        self,
        payload,
        status_code=200,
    ):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(
                f"HTTP {self.status_code}"
            )

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, payload):
        self.payload = payload
        self.calls = 0

    def get(self, url, timeout=None):
        self.calls += 1

        return FakeResponse(
            self.payload
        )


def test_resolve_nse_cash_equity():
    session = FakeSession([
        {
            "token": "2885",
            "symbol": "RELIANCE-EQ",
            "name": "RELIANCE",
            "exch_seg": "NSE",
        },
        {
            "token": "9999",
            "symbol": "RELIANCE-BE",
            "name": "RELIANCE",
            "exch_seg": "NSE",
        },
    ])

    master = AngelInstrumentMaster(
        session=session
    )

    result = master.resolve_cash_equity(
        "NSE",
        "RELIANCE",
    )

    assert result.exchange == "NSE"
    assert result.tradingsymbol == "RELIANCE-EQ"
    assert result.symboltoken == "2885"


def test_master_is_cached():
    session = FakeSession([
        {
            "token": "2885",
            "symbol": "RELIANCE-EQ",
            "name": "RELIANCE",
            "exch_seg": "NSE",
        },
    ])

    master = AngelInstrumentMaster(
        session=session
    )

    master.resolve_cash_equity(
        "NSE",
        "RELIANCE",
    )

    master.resolve_cash_equity(
        "NSE",
        "RELIANCE",
    )

    assert session.calls == 1


def test_missing_symbol_fails_closed():
    session = FakeSession([
        {
            "token": "3045",
            "symbol": "SBIN-EQ",
            "name": "SBIN",
            "exch_seg": "NSE",
        },
    ])

    master = AngelInstrumentMaster(
        session=session
    )

    with pytest.raises(
        AngelInstrumentMasterError
    ):
        master.resolve_cash_equity(
            "NSE",
            "RELIANCE",
        )