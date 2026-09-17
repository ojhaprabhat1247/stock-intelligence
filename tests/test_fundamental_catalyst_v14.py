from datetime import datetime, timezone
from types import SimpleNamespace

from app.analysis.catalyst_adapter import financial_history_to_catalyst_events
from app.fundamentals.providers.schemas import RawFinancialPeriod


def _period(period: str, **values):
    defaults = dict(
        revenue=None,
        ebitda=None,
        ebit=None,
        pbt=None,
        pat=None,
        adjusted_pat=None,
        tax_expense=None,
        exceptional_items=None,
        eps=None,
    )
    defaults.update(values)
    return SimpleNamespace(period=period, **defaults)


def test_raw_period_preserves_result_quality_fields():
    period = RawFinancialPeriod(
        period="Q1FY27",
        pbt=100,
        pat=75,
        tax_expense=25,
        exceptional_items=-10,
        adjusted_pat=None,
    )
    assert period.pbt == 100
    assert period.tax_expense == 25
    assert period.exceptional_items == -10
    assert period.adjusted_pat is None


def test_adapter_exposes_exceptional_items_without_fabricating_adjusted_pat():
    quarters = (
        _period("Q1FY26", revenue=100, ebitda=20, ebit=15, pbt=13, pat=10, tax_expense=3, eps=1),
        _period("Q2FY26", revenue=105, ebitda=21, ebit=16, pbt=14, pat=11, tax_expense=3, eps=1.1),
        _period("Q3FY26", revenue=110, ebitda=22, ebit=17, pbt=15, pat=12, tax_expense=3, eps=1.2),
        _period("Q4FY26", revenue=115, ebitda=23, ebit=18, pbt=16, pat=13, tax_expense=3, eps=1.3),
        _period("Q1FY27", revenue=130, ebitda=30, ebit=24, pbt=18, pat=9, tax_expense=4, exceptional_items=-5, eps=0.9),
    )
    history = SimpleNamespace(
        source="NSE_OFFICIAL_FILINGS",
        symbol="TEST",
        quarterly=quarters,
        source_timestamp=datetime(2026, 7, 20, tzinfo=timezone.utc),
    )
    events = financial_history_to_catalyst_events(history)
    assert len(events) == 1
    metadata = events[0].metadata
    assert metadata["exceptional_items_available"] is True
    assert metadata["latest_exceptional_items"] == -5
    assert metadata["adjusted_profit_available"] is False
    assert metadata["latest_adjusted_profit"] is None
    assert metadata["adjusted_profit_policy"] == "VERIFIED_UPSTREAM_ONLY"


def test_adapter_reports_verified_adjusted_pat_when_upstream_supplies_it():
    quarters = (
        _period("Q1FY26", revenue=100, ebitda=20, pbt=15, pat=10, adjusted_pat=10, eps=1),
        _period("Q2FY26", revenue=105, ebitda=21, pbt=16, pat=11, adjusted_pat=11, eps=1.1),
        _period("Q3FY26", revenue=110, ebitda=22, pbt=17, pat=12, adjusted_pat=12, eps=1.2),
        _period("Q4FY26", revenue=115, ebitda=23, pbt=18, pat=13, adjusted_pat=13, eps=1.3),
        _period("Q1FY27", revenue=125, ebitda=28, pbt=20, pat=14, adjusted_pat=16, eps=1.4),
    )
    history = SimpleNamespace(
        source="NSE_OFFICIAL_FILINGS",
        symbol="TEST",
        quarterly=quarters,
        source_timestamp=None,
    )
    event = financial_history_to_catalyst_events(history)[0]
    assert event.metadata["adjusted_profit_available"] is True
    assert event.metadata["latest_adjusted_profit"] == 16
    assert event.metadata["adjusted_profit_growth"] == 60.0
