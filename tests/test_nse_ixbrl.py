from app.fundamentals.providers.nse_ixbrl import (
    parse_nse_ixbrl,
)


HTML = """
<html>
<body>

<div>Amount in (Lakhs)</div>

<table>
<tr><td>NSE Symbol</td><td>RELIANCE</td></tr>
<tr>
<td>Nature of report standalone or consolidated</td>
<td>Consolidated</td>
</tr>
<tr><td>Reporting Quarter</td><td>Fourth quarter</td></tr>
<tr>
<td>End date and time of board meeting</td>
<td>24-04-2026 19:11:00</td>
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
<td>2,98,62,100.00</td>
<td>10,75,67,500.00</td>
</tr>

<tr>
<td>Total profit before tax</td>
<td>27,19,500.00</td>
<td>1,23,16,200.00</td>
</tr>

<tr>
<td>Finance costs</td>
<td>10,00,000.00</td>
<td>40,00,000.00</td>
</tr>

<tr>
<td>Depreciation, depletion and amortisation expense</td>
<td>14,80,800.00</td>
<td>57,68,800.00</td>
</tr>

<tr>
<td>Profit or loss, attributable to owners of parent</td>
<td>16,97,100.00</td>
<td>80,77,500.00</td>
</tr>

<tr>
<td>Basic earnings (loss) per share from continuing
and discontinued operations</td>
<td>12.54</td>
<td>59.69</td>
</tr>
</table>

<table>
<tr><td>Total assets</td><td>21,78,14,000.00</td></tr>
<tr><td>Total equity</td><td>10,85,86,600.00</td></tr>

<tr>
<td>Borrowings, non-current</td>
<td>2,70,75,100.00</td>
</tr>

<tr>
<td>Borrowings, current</td>
<td>1,03,67,000.00</td>
</tr>

<tr>
<td>Inventories</td>
<td>1,00,00,000.00</td>
</tr>

<tr>
<td>Trade receivables, current</td>
<td>50,00,000.00</td>
</tr>

<tr>
<td>Cash and cash equivalents</td>
<td>1,45,97,700.00</td>
</tr>
</table>

<table>
<tr>
<td>Net cash flows from (used in) operating activities</td>
<td>1,92,11,300.00</td>
</tr>

<tr>
<td>Purchase of property, plant and equipment</td>
<td>1,22,91,600.00</td>
</tr>

<tr>
<td>Purchase of intangible assets</td>
<td>10,00,000.00</td>
</tr>
</table>

</body>
</html>
"""


def test_parse_realistic_nse_indas():
    result = parse_nse_ixbrl(
        HTML,
        "https://example.test/xbrl.html",
    )

    assert result.symbol == "RELIANCE"
    assert result.nature == "CONSOLIDATED"

    assert result.quarterly.period == "Q4FY2026"

    assert result.annual is not None
    assert result.annual.period == "FY2026"

    assert result.unit == "INR_CRORE"


def test_lakh_values_are_normalized_to_crore():
    result = parse_nse_ixbrl(
        HTML,
        "https://example.test/xbrl.html",
    )

    assert result.annual is not None

    # 10,75,67,500 lakh / 100
    # = 10,75,675 crore
    assert result.annual.revenue == 1075675.0

    # 80,77,500 lakh / 100
    # = 80,775 crore
    assert result.annual.pat == 80775.0


def test_balance_sheet_is_parsed():
    result = parse_nse_ixbrl(
        HTML,
        "https://example.test/xbrl.html",
    )

    assert result.annual is not None

    # 2,70,75,100 + 1,03,67,000 lakh
    # = 3,74,42,100 lakh
    # = 3,74,421 crore
    assert result.annual.total_debt == 374421.0

    # 21,78,14,000 lakh
    # = 21,78,140 crore
    assert result.annual.total_assets == 2178140.0


def test_cashflow_and_capex_are_parsed():
    result = parse_nse_ixbrl(
        HTML,
        "https://example.test/xbrl.html",
    )

    assert result.annual is not None

    # 1,92,11,300 lakh
    # = 1,92,113 crore
    assert result.annual.cfo == 192113.0

    # PPE + intangible purchases:
    # 1,22,91,600 + 10,00,000 lakh
    # = 1,32,91,600 lakh
    # = 1,32,916 crore
    assert result.annual.capex == 132916.0