import pytest

from app.fundamentals.providers.base import (
    FundamentalDataValidationError,
)
from app.fundamentals.providers.normalizer import (
    normalize_financial_number,
    normalize_fundamental_payload,
)
from app.fundamentals.providers.schemas import (
    RawFinancialPeriod,
    RawFundamentalPayload,
)


def test_normalize_plain_number():
    assert normalize_financial_number("1,234.50") == 1234.50


def test_normalize_rupee_number():
    assert normalize_financial_number("₹ 2,500") == 2500.0


def test_normalize_parentheses_as_negative():
    assert normalize_financial_number("(125.50)") == -125.50


def test_normalize_percentage():
    assert normalize_financial_number("18.5%") == 18.5


def test_normalize_missing_values():
    assert normalize_financial_number(None) is None
    assert normalize_financial_number("-") is None
    assert normalize_financial_number("N/A") is None


def test_invalid_number_fails_closed():
    with pytest.raises(FundamentalDataValidationError):
        normalize_financial_number("abc")


def test_payload_normalization():
    payload = RawFundamentalPayload(
        symbol="reliance",
        annual=(
            RawFinancialPeriod(
                period="FY2025",
                revenue="1,000",
                pat="100",
                eps="10.5",
                cfo="120",
                capex="40",
                total_debt="200",
            ),
            RawFinancialPeriod(
                period="FY2026",
                revenue="1,200",
                pat="150",
                eps="15.2",
                cfo="180",
                capex="50",
                total_debt="175",
            ),
        ),
        source="NSE",
        source_timestamp="2026-05-08T16:07:17",
    )

    history = normalize_fundamental_payload(payload)

    assert history.symbol == "RELIANCE"
    assert len(history.annual) == 2
    assert history.annual[1].revenue == 1200.0
    assert history.annual[1].pat == 150.0
    assert history.annual[1].cfo == 180.0


def test_payload_preserves_missing_data():
    payload = RawFundamentalPayload(
        symbol="TEST",
        quarterly=(
            RawFinancialPeriod(
                period="Q1FY2027",
                revenue="500",
                pat=None,
                cfo=None,
            ),
        ),
        source="NSE",
    )

    history = normalize_fundamental_payload(payload)

    assert history.quarterly[0].pat is None
    assert history.quarterly[0].cfo is None