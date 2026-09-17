from datetime import datetime, timezone
from types import SimpleNamespace

from app.analysis.catalyst_adapter import (
    CATALYST_ADAPTER_VERSION,
    financial_history_to_catalyst_events,
)


def _period(period, *, revenue, ebitda, pat, eps, provenance=None):
    return SimpleNamespace(
        period=period,
        revenue=revenue,
        ebitda=ebitda,
        ebit=None,
        ebitda_provenance=provenance,
        ebit_provenance=None,
        pbt=None,
        tax_expense=None,
        exceptional_items=None,
        adjusted_pat=None,
        pat=pat,
        eps=eps,
    )


def _history(provenance):
    return SimpleNamespace(
        source="NSE_OFFICIAL_FILINGS",
        symbol="TEST",
        source_timestamp=datetime(2026, 7, 20, tzinfo=timezone.utc),
        quarterly=(
            _period("Q1FY26", revenue=100, ebitda=20, pat=10, eps=1.0, provenance=provenance),
            _period("Q2FY26", revenue=105, ebitda=21, pat=11, eps=1.1, provenance=provenance),
            _period("Q3FY26", revenue=110, ebitda=22, pat=12, eps=1.2, provenance=provenance),
            _period("Q4FY26", revenue=115, ebitda=23, pat=13, eps=1.3, provenance=provenance),
            _period("Q1FY27", revenue=125, ebitda=30, pat=8, eps=0.8, provenance=provenance),
        ),
    )


def test_adapter_version_v141():
    assert CATALYST_ADAPTER_VERSION == "nse-financial-catalyst-v1.4.1"


def test_derived_ebitda_is_marked_as_proxy_and_discounted():
    derived = financial_history_to_catalyst_events(
        _history("DERIVED_PBT_PLUS_FINANCE_COST_PLUS_DEPRECIATION")
    )[0]
    reported = financial_history_to_catalyst_events(_history(None))[0]

    assert derived.metadata["operating_evidence_quality"] == "DERIVED_PROXY"
    assert derived.metadata["operating_metric_is_proxy"] is True
    assert derived.metadata["operating_evidence_factor"] == 0.55
    assert derived.metadata["possible_non_operating_distortion"] is True
    assert derived.confidence < reported.confidence
    assert any("Derived EBITDA proxy" in item for item in derived.metadata["evidence"])


def test_reported_or_upstream_metric_keeps_full_weight_for_backward_compatibility():
    event = financial_history_to_catalyst_events(_history(None))[0]
    assert event.metadata["operating_evidence_quality"] == "REPORTED_OR_UPSTREAM"
    assert event.metadata["operating_metric_is_proxy"] is False
    assert event.metadata["operating_evidence_factor"] == 1.0


def test_proxy_strength_does_not_claim_confirmed_operating_divergence():
    event = financial_history_to_catalyst_events(
        _history("DERIVED_PBT_PLUS_FINANCE_COST_PLUS_DEPRECIATION")
    )[0]
    assert event.metadata["profit_divergence"] is True
    assert event.metadata["divergence_type"] == (
        "OPERATING_PROXY_STRONG_BOTTOM_LINE_WEAK_UNCONFIRMED"
    )
