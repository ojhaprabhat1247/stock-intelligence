from app.fundamentals.providers.nse_official import (
    NSEOfficialPayloadFetcher,
)
from app.fundamentals.providers.nse_transport import (
    NSEFilingRecord,
)


HTML = """
<html>
<body>

<div>Amount in (Lakhs)</div>

<table>
<tr><td>NSE Symbol</td><td>TEST</td></tr>

<tr>
<td>Nature of report standalone or consolidated</td>
<td>Consolidated</td>
</tr>

<tr>
<td>Reporting Quarter</td>
<td>Fourth quarter</td>
</tr>

<tr>
<td>Date of board meeting when results were approved</td>
<td>20-04-2026</td>
</tr>
</table>

<table>
<tr>
<td>Date of end of reporting period</td>
<td>31-03-2026</td>
<td>31-03-2026</td>
</tr>

<tr>
<td>Revenue from operations</td>
<td>10,000</td>
<td>40,000</td>
</tr>

<tr>
<td>Total profit (loss) for period</td>
<td>1,000</td>
<td>4,000</td>
</tr>

<tr>
<td>Basic earnings per share</td>
<td>2</td>
<td>8</td>
</tr>
</table>

</body>
</html>
"""


class FakeTransport:
    def list_financial_filings(
        self,
        symbol,
        size=50,
    ):
        return [
            NSEFilingRecord(
                symbol=symbol,
                xbrl_url="https://example.test/test.html",
                raw={},
            )
        ]

    def fetch_xbrl_html(self, url):
        return HTML


def test_official_fetcher_builds_payload():
    fetcher = NSEOfficialPayloadFetcher(
        transport=FakeTransport()
    )

    payload = fetcher("TEST")

    assert payload.symbol == "TEST"
    assert len(payload.annual) == 1
    assert len(payload.quarterly) == 1

    assert payload.annual[0].period == "FY2026"


def test_official_fetcher_prefers_consolidated():
    fetcher = NSEOfficialPayloadFetcher(
        transport=FakeTransport()
    )

    payload = fetcher("TEST")

    assert (
        payload.raw_data["reporting_basis"]
        == "CONSOLIDATED"
    )