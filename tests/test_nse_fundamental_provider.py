import pytest

from app.fundamentals.providers.base import (
    FundamentalDataUnavailableError,
)
from app.fundamentals.providers.nse import NSEFundamentalProvider
from app.fundamentals.providers.schemas import (
    CompanyFinancialType,
    RawFinancialPeriod,
    RawFundamentalPayload,
)


def fake_nse_fetcher(symbol: str) -> RawFundamentalPayload:
    return RawFundamentalPayload(
        symbol=symbol,
        annual=(
            RawFinancialPeriod(
                period="FY2025",
                revenue="1000",
                pat="100",
                eps="10",
                cfo="120",
                capex="40",
            ),
            RawFinancialPeriod(
                period="FY2026",
                revenue="1200",
                pat="140",
                eps="14",
                cfo="170",
                capex="50",
            ),
        ),
        source="NSE",
        source_timestamp="2026-05-08T16:07:17",
        company_type=CompanyFinancialType.GENERAL,
        raw_data={
            "source_url": "https://example.test/filing"
        },
    )


def test_nse_provider_returns_normalized_history():
    provider = NSEFundamentalProvider(
        payload_fetcher=fake_nse_fetcher
    )

    result = provider.get_history(" reliance ")

    assert result.history.symbol == "RELIANCE"
    assert result.metadata.provider == "NSE"
    assert result.metadata.symbol == "RELIANCE"

    assert len(result.history.annual) == 2
    assert result.history.annual[-1].revenue == 1200.0


def test_nse_provider_preserves_source_url():
    provider = NSEFundamentalProvider(
        payload_fetcher=fake_nse_fetcher
    )

    result = provider.get_history("RELIANCE")

    assert (
        result.metadata.source_url
        == "https://example.test/filing"
    )


def test_nse_provider_without_transport_fails_closed():
    provider = NSEFundamentalProvider()

    with pytest.raises(
        FundamentalDataUnavailableError,
        match="transport is not configured",
    ):
        provider.get_history("RELIANCE")


def test_nse_provider_rejects_symbol_mismatch():
    def wrong_fetcher(symbol: str) -> RawFundamentalPayload:
        return RawFundamentalPayload(
            symbol="TCS",
            annual=(
                RawFinancialPeriod(
                    period="FY2026",
                    revenue=100,
                ),
            ),
            source="NSE",
        )

    provider = NSEFundamentalProvider(
        payload_fetcher=wrong_fetcher
    )

    with pytest.raises(
        FundamentalDataUnavailableError,
        match="does not match",
    ):
        provider.get_history("RELIANCE")


def test_nse_provider_rejects_empty_symbol():
    provider = NSEFundamentalProvider(
        payload_fetcher=fake_nse_fetcher
    )

    with pytest.raises(ValueError):
        provider.get_history(" ")