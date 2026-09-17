from datetime import datetime, timezone

import pytest

from app.fundamentals.models import FundamentalHistory, FinancialPeriod
from app.fundamentals.providers import (
    FundamentalDataProvider,
    FundamentalDataValidationError,
    FundamentalProviderMetadata,
    FundamentalProviderResult,
    validate_fundamental_history,
)


class FakeFundamentalProvider(FundamentalDataProvider):
    name = "FAKE"

    def get_history(self, symbol: str) -> FundamentalProviderResult:
        symbol = self.normalize_symbol(symbol)

        history = FundamentalHistory(
            symbol=symbol,
            annual=(
                FinancialPeriod(
                    period="FY2025",
                    revenue=1000.0,
                    pat=100.0,
                    eps=10.0,
                    cfo=120.0,
                    capex=40.0,
                    total_debt=200.0,
                ),
                FinancialPeriod(
                    period="FY2026",
                    revenue=1200.0,
                    pat=140.0,
                    eps=14.0,
                    cfo=170.0,
                    capex=50.0,
                    total_debt=180.0,
                ),
            ),
            quarterly=(),
            source=self.name,
            source_timestamp=None,
        )

        validate_fundamental_history(history)

        metadata = FundamentalProviderMetadata(
            provider=self.name,
            symbol=symbol,
            fetched_at=datetime.now(timezone.utc),
        )

        return FundamentalProviderResult(
            history=history,
            metadata=metadata,
        )


def test_provider_normalizes_symbol():
    provider = FakeFundamentalProvider()

    result = provider.get_history(" reliance ")

    assert result.history.symbol == "RELIANCE"
    assert result.metadata.symbol == "RELIANCE"
    assert result.metadata.provider == "FAKE"


def test_normalize_symbol_rejects_empty():
    provider = FakeFundamentalProvider()

    with pytest.raises(ValueError):
        provider.get_history("   ")


def test_normalize_symbol_rejects_non_string():
    provider = FakeFundamentalProvider()

    with pytest.raises(ValueError):
        provider.get_history(123)  # type: ignore[arg-type]


def test_validator_accepts_valid_history():
    provider = FakeFundamentalProvider()

    result = provider.get_history("RELIANCE")

    validated = validate_fundamental_history(result.history)

    assert validated is result.history
    assert len(validated.annual) == 2


def test_validator_rejects_wrong_object():
    with pytest.raises(FundamentalDataValidationError):
        validate_fundamental_history({})  # type: ignore[arg-type]


def test_validator_rejects_empty_history():
    history = FundamentalHistory(
        symbol="RELIANCE",
        annual=(),
        quarterly=(),
        source="TEST",
        source_timestamp=None,
    )

    with pytest.raises(
        FundamentalDataValidationError,
        match="no financial periods",
    ):
        validate_fundamental_history(history)


def test_validator_allows_missing_values():
    history = FundamentalHistory(
        symbol="RELIANCE",
        annual=(
            FinancialPeriod(
                period="FY2026",
                revenue=None,
                pat=None,
                eps=None,
                cfo=None,
            ),
        ),
        quarterly=(),
        source="TEST",
        source_timestamp=None,
    )

    validated = validate_fundamental_history(history)

    assert validated.annual[0].revenue is None
    assert validated.annual[0].pat is None


def test_validator_allows_negative_profit_and_cash_flow():
    history = FundamentalHistory(
        symbol="TURNAROUND",
        annual=(
            FinancialPeriod(
                period="FY2026",
                revenue=500.0,
                pat=-50.0,
                eps=-5.0,
                cfo=-20.0,
                capex=30.0,
            ),
        ),
        quarterly=(),
        source="TEST",
        source_timestamp=None,
    )

    validated = validate_fundamental_history(history)

    assert validated.annual[0].pat == -50.0
    assert validated.annual[0].cfo == -20.0


def test_validator_rejects_negative_revenue():
    history = FundamentalHistory(
        symbol="TEST",
        annual=(
            FinancialPeriod(
                period="FY2026",
                revenue=-100.0,
            ),
        ),
        quarterly=(),
        source="TEST",
        source_timestamp=None,
    )

    with pytest.raises(
        FundamentalDataValidationError,
        match="revenue cannot be negative",
    ):
        validate_fundamental_history(history)


def test_validator_rejects_duplicate_periods():
    history = FundamentalHistory(
        symbol="TEST",
        annual=(
            FinancialPeriod(
                period="FY2026",
                revenue=100.0,
            ),
            FinancialPeriod(
                period="FY2026",
                revenue=120.0,
            ),
        ),
        quarterly=(),
        source="TEST",
        source_timestamp=None,
    )

    with pytest.raises(
        FundamentalDataValidationError,
        match="duplicate annual period",
    ):
        validate_fundamental_history(history)


def test_validator_rejects_nan():
    history = FundamentalHistory(
        symbol="TEST",
        annual=(
            FinancialPeriod(
                period="FY2026",
                revenue=float("nan"),
            ),
        ),
        quarterly=(),
        source="TEST",
        source_timestamp=None,
    )

    with pytest.raises(
        FundamentalDataValidationError,
        match="must be finite",
    ):
        validate_fundamental_history(history)