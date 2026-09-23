from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import json

import pytest

from app.fundamentals.models import CompanyFinancialType, FinancialPeriod, FundamentalHistory
from app.valuation import PriceReference, ShareBasisReconciliation, ValuationInputs, analyze_valuation
from app.valuation.outputs import decision_evidence, valuation_output
from app.valuation.policy import POLICY

NOW = datetime(2026, 9, 23, 8, tzinfo=timezone.utc)


def period(label, start, end, eps=10., **changes):
    end = date.fromisoformat(end)
    return FinancialPeriod(label, eps=eps, metadata={
        "period_start": date.fromisoformat(start), "period_end": end,
        "available_at": datetime.combine(end + timedelta(days=30), datetime.min.time(), timezone.utc),
        "availability_basis": "VERIFIED_PUBLICATION", "reporting_basis": "CONSOLIDATED",
        "source_url": "https://example.test/verified-fixture/" + label, "currency": "INR",
        "eps_verified": True, "eps_kind": "BASIC", "eps_scope": "TOTAL",
        "eps_comparable_basis": "VERIFIED_COMMON_SHARE_BASIS_FIXTURE",
    }, **changes)


def history(*, weak=False, quarters=True, annual=True):
    old = period("FY2025", "2024-04-01", "2025-03-31", revenue=100., pat=10.,
        ebit=15., total_equity=100., total_debt=20., interest_expense=2., cfo=12., capex=2.)
    new = period("FY2026", "2025-04-01", "2026-03-31", revenue=130., pat=15.,
        ebit=20., total_equity=120., total_debt=20., interest_expense=2., cfo=18., capex=3.)
    if weak:
        new = replace(new, revenue=80., pat=5., cfo=-2., total_debt=300., interest_expense=18.)
    qs = (
        period("Q2FY2026", "2025-07-01", "2025-09-30", eps=2.),
        period("Q3FY2026", "2025-10-01", "2025-12-31", eps=3.),
        period("Q4FY2026", "2026-01-01", "2026-03-31", eps=4.),
        period("Q1FY2027", "2026-04-01", "2026-06-30", eps=1.),
    )
    return FundamentalHistory("TEST", (old, new) if annual else (), qs if quarters else (), source="VERIFIED_FIXTURE",
        company_type=CompanyFinancialType.GENERAL, company_type_source="https://example.test/company-classification",
        company_type_available_at=NOW - timedelta(days=365))


def evaluate(pe=20., *, financials=None, mode="LIVE", price=None, now=NOW, policy=POLICY):
    return analyze_valuation(ValuationInputs("TEST", now,
        price or PriceReference(pe * 10., now, now, "LAST_CLOSE"),
        financials if financials is not None else history(), mode), policy=policy)


def test_positive_ttm_eps_and_reciprocal_yield_share_one_coverage_budget():
    value = evaluate()
    assert value.metrics["pe"].value == 20
    assert value.metrics["earnings_yield"].value == 5
    assert value.metrics["pe"].denominator == 10
    assert value.metrics["pe"].basis == "TTM_FOUR_QUARTERS"
    assert value.coverage == 64 and value.confidence == 54.4
    assert len(value.metrics["pe"].periods) == 4


@pytest.mark.parametrize("eps", [0., -1.])
def test_non_positive_eps_is_not_meaningful_and_not_a_bullish_score(eps):
    h = history()
    h = replace(h, quarterly=tuple(replace(p, eps=eps) for p in h.quarterly))
    result = evaluate(financials=h)
    assert result.metrics["pe"].status == "NOT_MEANINGFUL" and result.metrics["pe"].value is None
    assert result.score is None and result.state.value == "UNAVAILABLE"
    assert decision_evidence(result)["available"] is False


@pytest.mark.parametrize("metric", ["pb", "ev_ebitda", "price_sales", "fcf_yield"])
def test_unsupported_metrics_do_not_invent_shares_or_market_cap(metric):
    value = evaluate().metrics[metric]
    assert value.status == "UNAVAILABLE" and value.value is None and value.reason


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "gap", "ytd", "missing_eps", "unverified_basis", "mixed_basis"])
def test_invalid_ttm_unavailable_without_annual_fallback(mutation):
    h = history(annual=False)
    qs = list(h.quarterly)
    if mutation in {"missing", "gap"}:
        qs.pop(0 if mutation == "missing" else 1)
    elif mutation == "duplicate":
        qs.append(qs[-1])
    elif mutation == "ytd":
        qs[-1] = replace(qs[-1], metadata={**qs[-1].metadata, "period_start": date(2025, 4, 1)})
    elif mutation == "missing_eps":
        qs[-1] = replace(qs[-1], eps=None)
    elif mutation == "unverified_basis":
        qs[-1] = replace(qs[-1], metadata={**qs[-1].metadata, "eps_comparable_basis": None})
    elif mutation == "mixed_basis":
        qs[-1] = replace(qs[-1], metadata={**qs[-1].metadata, "reporting_basis": "STANDALONE"})
    result = evaluate(financials=replace(h, quarterly=tuple(qs)), policy=replace(POLICY, annual_fallback=False))
    assert result.state.value == "UNAVAILABLE" and result.metrics["pe"].value is None


def test_unreconciled_annual_fallback_is_display_only():
    value = evaluate(financials=history(quarters=False))
    assert value.metrics["pe"].basis == "ANNUAL_REPORTED_FALLBACK"
    assert "ANNUAL_EPS_IS_NOT_TTM" in value.warnings
    assert value.metrics["pe"].value == 20 and value.metrics["pe"].status == "AVAILABLE"
    assert "POST_FILING_CORPORATE_ACTION_ADJUSTMENTS_UNVERIFIED" in value.warnings
    assert value.state.value == "REASONABLE" and value.coverage == 64
    assert value.score is None and value.confidence == 0 and not value.decision_eligible
    evidence = decision_evidence(value)
    assert not evidence["available"] and evidence["score"] is None and evidence["confidence"] == 0
    assert "SHARE_BASIS_OR_CORPORATE_ACTION_RECONCILIATION_UNVERIFIED" in evidence["reasons"]


@pytest.mark.parametrize("pe,weak,state", [(20, False, "REASONABLE"), (45, False, "PREMIUM_JUSTIFIED"),
    (45, True, "STRETCHED"), (100, False, "EXTREME_EXPECTATIONS"), (100, True, "EXTREME_EXPECTATIONS"),
    (10, True, "VALUE_TRAP_RISK"), (10, False, "REASONABLE")])
def test_business_conditioned_states(pe, weak, state):
    result = evaluate(pe, financials=history(weak=weak))
    assert result.state.value == state
    assert decision_evidence(result)["veto"] is False


def test_low_multiple_alone_cannot_be_bullish_or_high_multiple_alone_bearish():
    for pe in (5., 150.):
        result = evaluate(pe, financials=history(annual=False))
        assert result.metrics["pe"].value == pe
        assert result.state.value == "UNAVAILABLE" and result.score is None and result.confidence == 0
        assert result.coverage == 24


def test_missing_context_reduces_coverage_without_redistributing_weights():
    h = history()
    annual = h.annual[:-1] + (replace(h.annual[-1], cfo=None, total_debt=None),)
    result = evaluate(financials=replace(h, annual=annual))
    assert result.coverage == 44 and result.confidence < evaluate().confidence


def test_negative_fcf_alone_does_not_create_value_trap():
    h = history()
    h = replace(h, annual=h.annual[:-1] + (replace(h.annual[-1], capex=100.),))
    assert evaluate(10., financials=h).state.value == "MIXED_CONTEXT"


def test_future_period_does_not_change_same_as_of_output_or_business_context():
    h = history()
    future = period("FY2027", "2026-04-01", "2027-03-31", eps=10000., revenue=99999., pat=99999.)
    assert evaluate(financials=replace(h, annual=h.annual + (future,))) == evaluate(financials=h)
    q = period("Q2FY2027", "2026-07-01", "2026-09-30", eps=99999.)
    assert evaluate(financials=replace(h, quarterly=h.quarterly + (q,))) == evaluate(financials=h)


def test_quarter_end_not_publication_and_future_publication_blocks_ttm():
    h = history(annual=False)
    latest = replace(h.quarterly[-1], metadata={**h.quarterly[-1].metadata, "available_at": NOW + timedelta(seconds=1)})
    result = evaluate(financials=replace(h, quarterly=h.quarterly[:-1] + (latest,)))
    assert result.metrics["pe"].value is None
    absent = replace(latest, metadata={**latest.metadata, "available_at": None})
    assert evaluate(financials=replace(h, quarterly=h.quarterly[:-1] + (absent,))).metrics["pe"].value is None


def test_publication_equality_is_eligible():
    h = history()
    p = replace(h.quarterly[-1], metadata={**h.quarterly[-1].metadata, "available_at": NOW})
    assert evaluate(financials=replace(h, quarterly=h.quarterly[:-1] + (p,))).metrics["pe"].value == 20


def test_strict_replay_never_uses_current_financials_even_with_past_publication():
    result = evaluate(mode="HISTORICAL_REPLAY")
    assert result.state.value == "UNAVAILABLE" and result.score is None
    assert result.unavailable_reasons == ("HISTORICAL_AS_OF_FUNDAMENTALS_UNAVAILABLE",)
    assert result.metrics["pe"].value is None


@pytest.mark.parametrize("price", [
    PriceReference(200., NOW + timedelta(seconds=1), NOW + timedelta(seconds=1), "LAST_CLOSE"),
    PriceReference(200., NOW - timedelta(days=365), NOW - timedelta(days=365), "LAST_CLOSE"),
    PriceReference(float("nan"), NOW, NOW, "LAST_CLOSE"),
    PriceReference(0., NOW, NOW, "LAST_CLOSE"),
    PriceReference(200., NOW.replace(tzinfo=None), NOW, "LAST_CLOSE"),
    PriceReference(200., NOW, NOW, "LAST_CLOSE", currency="USD"),
])
def test_invalid_future_old_or_mismatched_price_unavailable(price):
    value = evaluate(price=price)
    assert value.state.value == "UNAVAILABLE" and value.score is None
    json.dumps(valuation_output(value), allow_nan=False)


def test_new_listing_and_no_metrics_graceful():
    h = FundamentalHistory("TEST", quarterly=history().quarterly[-1:], source="FIXTURE")
    result = evaluate(financials=h)
    assert result.state.value == "UNAVAILABLE"
    assert result.context["peer_context"]["reason"] == "UNKNOWN_SECTOR"
    assert result.context["historical_context"]["status"] == "UNAVAILABLE"


def test_same_inputs_deterministic_and_outputs_are_json_without_internal_objects():
    original = history()
    copy = deepcopy(original)
    first, second = evaluate(financials=original), evaluate(financials=original)
    assert first == second and original == copy
    output = valuation_output(first)
    assert output["state"] == "REASONABLE" and output["execution_authority"] is False
    assert output["price_as_of"] == NOW.isoformat()
    json.dumps(output, allow_nan=False)


def test_missing_availability_never_uses_source_timestamp_fallback():
    h = history()
    h = replace(h, source_timestamp=NOW,
        annual=tuple(replace(p, metadata={}) for p in h.annual),
        quarterly=tuple(replace(p, metadata={}) for p in h.quarterly))
    assert evaluate(financials=h).unavailable_reasons == ("NO_AS_OF_FINANCIAL_PERIODS",)


def test_stale_annual_and_quarter_data_do_not_produce_current_valuation():
    now = NOW + timedelta(days=800)
    assert evaluate(now=now).state.value == "UNAVAILABLE"


def test_order_independent_financial_inputs():
    h = history()
    assert evaluate(financials=h) == evaluate(financials=replace(h,
        annual=tuple(reversed(h.annual)), quarterly=tuple(reversed(h.quarterly))))


@pytest.mark.parametrize("equity", [0., -10.])
def test_non_positive_equity_is_capital_stress_not_cheap_strength(equity):
    h = history(weak=True)
    h = replace(h, annual=h.annual[:-1] + (replace(h.annual[-1], total_equity=equity, cfo=10., capex=0.),))
    result = evaluate(10., financials=h)
    assert result.state.value == "VALUE_TRAP_RISK"
    assert result.context["capital_quality"]["equity_impaired"]


def test_negative_cfo_remains_weak_when_capex_missing():
    h = history(weak=True)
    h = replace(h, annual=h.annual[:-1] + (replace(h.annual[-1], capex=None, total_debt=0., interest_expense=1.),))
    result = evaluate(10., financials=h)
    assert result.state.value == "VALUE_TRAP_RISK"
    assert result.context["cashflow_quality"]["weak"]


@pytest.mark.parametrize("field", ["eps_kind", "eps_scope"])
def test_eps_semantics_must_be_explicit(field):
    h = history(annual=False)
    h = replace(h, quarterly=tuple(replace(p, metadata={**p.metadata, field: None}) for p in h.quarterly))
    assert evaluate(financials=h).metrics["pe"].value is None


def reconciled_price(**proof_changes):
    proof = ShareBasisReconciliation("VERIFIED_COMMON_SHARE_BASIS_FIXTURE", NOW, NOW,
                                    "https://example.test/corporate-action-reconciliation")
    return PriceReference(200., NOW, NOW, "LAST_CLOSE",
                          share_basis_reconciliation=replace(proof, **proof_changes))


def test_explicit_reconciled_annual_basis_can_supply_directional_evidence():
    result = evaluate(financials=history(quarters=False), price=reconciled_price())
    assert result.decision_eligible and result.score == 65 and result.confidence == 44.8
    assert decision_evidence(result)["available"]
    assert result.share_basis_comparability["status"] == "PRICE_EPS_BASIS_RECONCILED"
    assert "ANNUAL_EPS_IS_NOT_TTM" in result.warnings
    assert "POST_FILING_CORPORATE_ACTION_ADJUSTMENTS_UNVERIFIED" not in result.warnings


@pytest.mark.parametrize("proof_changes", [
    {"basis_id": "POST_SPLIT_2_FOR_1"}, {"basis_id": "POST_BONUS_1_FOR_1"},
    {"available_at": NOW + timedelta(seconds=1)},
    {"available_at": NOW.replace(tzinfo=None)},
    {"reconciled_through": NOW - timedelta(seconds=1)},
    {"reconciled_through": NOW + timedelta(seconds=1)},
    {"source": ""}, {"source": " "},
])
def test_invalid_or_noncausal_reconciliation_never_releases_annual_evidence(proof_changes):
    result = evaluate(financials=history(quarters=False), price=reconciled_price(**proof_changes))
    assert result.metrics["pe"].value == 20
    assert not result.decision_eligible and result.score is None and result.confidence == 0
    assert not decision_evidence(result)["available"]


def test_eps_basis_id_alone_or_price_attestation_without_eps_basis_is_insufficient():
    h = history(quarters=False)
    assert not evaluate(financials=h).decision_eligible
    h = replace(h, annual=tuple(replace(p, metadata={**p.metadata, "eps_comparable_basis": None}) for p in h.annual))
    assert not evaluate(financials=h, price=reconciled_price()).decision_eligible


@pytest.mark.parametrize("factor", [0., .01, .7, 1.])
def test_confidence_discount_cannot_bypass_annual_eligibility(factor):
    result = evaluate(financials=history(quarters=False), policy=replace(POLICY, annual_confidence_factor=factor))
    assert result.score is None and result.confidence == 0 and not result.decision_eligible
    # The adapter also blocks a populated informational score/confidence.
    evidence = decision_evidence(replace(result, score=65., confidence=44.8))
    assert not evidence["available"] and evidence["score"] is None and evidence["confidence"] == 0


def test_verified_ttm_keeps_existing_evidence_and_confidence():
    result = evaluate()
    assert result.decision_eligible and result.score == 65 and result.confidence == 54.4
    assert decision_evidence(result)["available"]
    assert result.share_basis_comparability["status"] == "TTM_VERIFIED_COMMON_BASIS"
    assert not evaluate(price=reconciled_price(basis_id="POST_SPLIT")).decision_eligible


@pytest.mark.parametrize("company_type", [CompanyFinancialType.BANK, CompanyFinancialType.NBFC,
    CompanyFinancialType.LIFE_INSURANCE, CompanyFinancialType.GENERAL_INSURANCE, CompanyFinancialType.REIT_INVIT])
@pytest.mark.parametrize("pe,weak", [(10., True), (45., False)])
def test_specialized_companies_never_run_generic_trap_or_premium_policy(company_type, pe, weak, monkeypatch):
    import app.valuation.engine as engine
    def forbidden(*args, **kwargs):
        pytest.fail("Industrial business policy ran for specialized company")
    monkeypatch.setattr(engine, "_context", forbidden)
    monkeypatch.setattr(engine, "_interpret", forbidden)
    result = evaluate(pe, financials=replace(history(weak=weak), company_type=company_type))
    assert result.metrics["pe"].value == pe and result.coverage == 24
    assert result.state.value == "UNAVAILABLE" and result.score is None and result.confidence == 0
    evidence = decision_evidence(result)
    assert not evidence["available"] and evidence["score"] is None and not evidence["veto"]
    assert f"SPECIALIZED_VALUATION_POLICY_REQUIRED:{company_type.value}" in evidence["reasons"]


@pytest.mark.parametrize("changes", [
    {"company_type": CompanyFinancialType.UNKNOWN}, {"company_type": "NOT_A_TYPE"},
    {"company_type_source": None}, {"company_type_source": " "},
    {"company_type_available_at": None}, {"company_type_available_at": NOW + timedelta(seconds=1)},
    {"company_type_available_at": NOW.replace(tzinfo=None)},
])
def test_unknown_or_unverified_general_type_fails_closed(changes, monkeypatch):
    import app.valuation.engine as engine
    monkeypatch.setattr(engine, "_context", lambda *args: pytest.fail("Unverified type entered generic policy"))
    result = evaluate(financials=replace(history(), **changes))
    assert result.metrics["pe"].value == 20 and result.state.value == "UNAVAILABLE"
    assert not result.decision_eligible and result.score is None
    assert not decision_evidence(result)["available"]


def test_verified_general_classification_at_evaluation_time_is_eligible():
    result = evaluate(financials=replace(history(), company_type_available_at=NOW))
    assert result.company_type == CompanyFinancialType.GENERAL and result.decision_eligible
    assert valuation_output(result)["company_type_source"] == history().company_type_source


@pytest.mark.parametrize("field,value", [("eps_kind", "DILUTED"), ("eps_scope", "CONTINUING_OPERATIONS"),
    ("eps_scope", "DISCONTINUED_OPERATIONS")])
def test_mixed_eps_kind_or_scope_never_forms_ttm(field, value):
    h = history(annual=False)
    last = replace(h.quarterly[-1], metadata={**h.quarterly[-1].metadata, field: value})
    result = evaluate(financials=replace(h, quarterly=h.quarterly[:-1] + (last,)))
    assert result.metrics["pe"].value is None and not result.decision_eligible


@pytest.mark.parametrize("scope,warn", [("TOTAL", False), ("ALL_OPERATIONS", False),
    ("Basic earnings (loss) per share from continuing operations", True),
    ("DISCONTINUED_OPERATIONS", True), ("Basic earnings per share", True)])
@pytest.mark.parametrize("annual", [True, False])
def test_eps_scope_remains_visible_and_non_total_basis_is_qualified(scope, warn, annual):
    h = history(quarters=not annual)
    def with_scope(p):
        return replace(p, metadata={**p.metadata, "eps_scope": scope})
    h = replace(h, annual=tuple(map(with_scope, h.annual)), quarterly=tuple(map(with_scope, h.quarterly)))
    result = evaluate(financials=h)
    assert result.metrics["pe"].value == 20
    assert valuation_output(result)["metrics"]["pe"]["eps_scope"] == scope
    assert ("EPS_SCOPE_NOT_VERIFIED_ALL_OPERATIONS" in result.warnings) is warn
