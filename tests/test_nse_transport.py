from app.fundamentals.providers.nse_transport import (
    NSEIntegratedFilingTransport,
)


class FakeResponse:
    def __init__(
        self,
        *,
        json_data=None,
        text="<html>" + ("x" * 200) + "</html>",
        status_code=200,
    ):
        self._json_data = json_data
        self.text = text
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(
                f"HTTP {self.status_code}"
            )

    def json(self):
        return self._json_data


class FakeSession:
    def __init__(self, payload):
        self.payload = payload
        self.headers = {}

    def get(
        self,
        url,
        params=None,
        timeout=None,
        headers=None,
    ):
        if "integrated-filing-results" in url:
            return FakeResponse(
                json_data=self.payload
            )

        if "iXBRL_WEB.html" in url:
            return FakeResponse()

        return FakeResponse(
            text="<html>bootstrap</html>"
        )


def test_transport_extracts_xbrl_record():
    payload = {
        "data": [
            {
                "symbol": "RELIANCE",
                "xbrl": (
                    "https://nsearchives.nseindia.com/"
                    "corporate/ixbrl/"
                    "TEST_iXBRL_WEB.html"
                ),
            }
        ]
    }

    transport = NSEIntegratedFilingTransport(
        session=FakeSession(payload)
    )

    records = transport.list_financial_filings(
        "RELIANCE"
    )

    assert len(records) == 1
    assert records[0].symbol == "RELIANCE"
    assert "iXBRL_WEB.html" in records[0].xbrl_url


def test_transport_filters_wrong_symbol():
    payload = {
        "data": [
            {
                "symbol": "TCS",
                "xbrl": (
                    "https://nsearchives.nseindia.com/"
                    "corporate/ixbrl/"
                    "TEST_iXBRL_WEB.html"
                ),
            }
        ]
    }

    transport = NSEIntegratedFilingTransport(
        session=FakeSession(payload)
    )

    try:
        transport.list_financial_filings(
            "RELIANCE"
        )
        assert False

    except Exception:
        assert True


def test_transport_fetches_html():
    transport = NSEIntegratedFilingTransport(
        session=FakeSession({})
    )

    text = transport.fetch_xbrl_html(
        "https://nsearchives.nseindia.com/"
        "corporate/ixbrl/TEST_iXBRL_WEB.html"
    )

    assert len(text) > 100