"""Regressions for capital availability and authoritative risk propagation."""

from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from itertools import product

import pytest

from app.analysis.decision_engine import apply_decision_engine
from app.analysis.risk_engine import calculate_trade_plan
from app.discovery.evidence import capital_evidence
from app.discovery.integration import apply_discovery_v1, build_discovery_candidate
from app.discovery.models import EvidenceStatus
from app.fundamentals.fundamental_engine import _build_score, analyze_fundamentals
from app.fundamentals.models import (
    BalanceSheetMetrics,
    CashFlowMetrics,
    FinancialPeriod,
    FundamentalAnalysis,
    FundamentalHistory,
    FundamentalTrajectory,
    GrowthMetrics,
    ProfitabilityMetrics,
)
from app.technical_v2.models import ENGINE_VERSION


NOW = datetime(2026, 9, 20, 10, tzinfo=timezone.utc)


def _analysis(cashflow=None, balance_sheet=None, profitability=None):
    cashflow = cashflow or CashFlowMetrics()
    balance_sheet = balance_sheet or BalanceSheetMetrics()
    profitability = profitability or ProfitabilityMetrics()
    return FundamentalAnalysis(
        symbol="TEST",
        cashflow=cashflow,
        balance_sheet=balance_sheet,
        profitability=profitability,
        score=_build_score(
            GrowthMetrics(), profitability, balance_sheet, cashflow,
            FundamentalTrajectory(),
        ),
    )


@pytest.mark.parametrize("present", list(product((False, True), repeat=3)))
def test_capital_availability_preserves_fixed_component_weights(present):
    analysis = _analysis(
        cashflow=CashFlowMetrics(cfo_to_pat=1.2) if present[0] else None,
        balance_sheet=BalanceSheetMetrics(debt_to_equity=0.0) if present[1] else None,
        profitability=ProfitabilityMetrics(roe=20.0) if present[2] else None,
    )
    evidence = capital_evidence(analysis)
    weights = (0.50, 0.30, 0.20)
    names = ("cashflow_score", "balance_sheet_score", "profitability_score")
    expected_coverage = sum(w for w, exists in zip(weights, present) if exists) * 100

    assert evidence.confidence == pytest.approx(expected_coverage)
    assert evidence.quality == pytest.approx(expected_coverage)
    for name, exists in zip(names, present):
        if not exists:
            # This is the real engine's ambiguous missing-score representation.
            assert getattr(analysis.score, name) == 0.0
    if not any(present):
        assert evidence.status == EvidenceStatus.UNAVAILABLE
        assert evidence.score is None
        return

    assert evidence.status == EvidenceStatus.AVAILABLE
    assert evidence.details["component_coverage"] == pytest.approx(expected_coverage)
    assert evidence.score == pytest.approx(50.0 + sum(
        weight * (getattr(analysis.score, name) - 50.0)
        for name, weight, exists in zip(names, weights, present) if exists
    ))
    for name, exists in zip(names, present):
        assert evidence.details[name] == (getattr(analysis.score, name) if exists else None)


def test_real_computed_zero_cashflow_score_remains_poor_available_evidence():
    # Negative cash conversion + weak profit quality computes a true zero.
    poor = analyze_fundamentals(FundamentalHistory(
        symbol="POOR", annual=(FinancialPeriod("FY26", pat=10.0, cfo=-10.0),),
    ))
    missing = analyze_fundamentals(FundamentalHistory(
        symbol="MISSING", annual=(FinancialPeriod("FY26"),),
    ))
    assert poor.score.cashflow_score == missing.score.cashflow_score == 0.0

    poor_evidence = capital_evidence(poor)
    missing_evidence = capital_evidence(missing)
    assert poor_evidence.status == EvidenceStatus.AVAILABLE
    assert poor_evidence.details["cashflow_score"] == 0.0
    assert poor_evidence.score == 25.0  # 50 + 50% * (0 - 50), no renormalization.
    assert poor_evidence.confidence == poor_evidence.quality == 50.0
    assert missing_evidence.status == EvidenceStatus.UNAVAILABLE
    assert missing_evidence.score is None
    assert missing_evidence.confidence == missing_evidence.quality == 0.0


def test_raw_metrics_and_trends_without_scorable_inputs_are_unavailable():
    analysis = _analysis(
        cashflow=CashFlowMetrics(cfo=100.0, cfo_trend="IMPROVING"),
        balance_sheet=BalanceSheetMetrics(net_debt=0.0, debt_trend="IMPROVING"),
        profitability=ProfitabilityMetrics(roe_trend="IMPROVING"),
    )
    evidence = capital_evidence(analysis)
    assert evidence.status == EvidenceStatus.UNAVAILABLE
    assert evidence.score is None


def test_positive_serialized_scores_do_not_manufacture_component_availability():
    analysis = _analysis()
    analysis = replace(analysis, score=replace(
        analysis.score, cashflow_score=100.0, balance_sheet_score=100.0,
        profitability_score=100.0,
    ))
    assert capital_evidence(analysis).status == EvidenceStatus.UNAVAILABLE


def test_zero_valued_component_input_is_available():
    analysis = _analysis(profitability=ProfitabilityMetrics(roe=0.0))
    evidence = capital_evidence(analysis)
    assert evidence.status == EvidenceStatus.AVAILABLE
    assert evidence.details["profitability_score"] == 40.0
    assert evidence.score == 48.0
    assert evidence.confidence == evidence.quality == 20.0


def _strong_record():
    rs = {"periods": {key: {"relative_return": 10.0} for key in ("1M", "3M", "6M")},
          "acceleration": "IMPROVING"}
    return {
        "symbol": "TEST", "decision": "WATCHLIST",
        "technical": {"bias": "BULLISH", "quality": "STRONG"},
        "technical_v2": {
            "engine_version": ENGINE_VERSION,
            "technical": {"bias": "BULLISH", "quality": "STRONG"},
            "as_of": NOW.isoformat(), "available_at": NOW.isoformat(),
            "technical_score": {"score": 100.0, "confidence": 100.0, "coverage": 100.0},
        },
        "market_rs": deepcopy(rs), "sector_rs": deepcopy(rs),
        "discovery": {"score": 99.0, "retained": True},
        "fundamental": {
            "status": "AVAILABLE", "trajectory": "RAPIDLY_IMPROVING",
            "score": 95.0, "confidence": 100.0, "source_timestamp": NOW.isoformat(),
        },
        "_discovery_v1_fundamental_analysis": _analysis(
            CashFlowMetrics(cfo_to_pat=1.2), BalanceSheetMetrics(debt_to_equity=0.0),
            ProfitabilityMetrics(roe=20.0),
        ),
        "catalyst_evidence": {
            "available": True, "score": 100.0, "confidence": 100.0,
            "metadata": {"as_of": NOW.isoformat()},
        },
        "trade_plan": {"status": "VALID", "rr1": 2.0, "stop_percent": 5.0},
    }


def _assert_rejected_without_execution_changes(record):
    before = deepcopy(record)
    candidate = build_discovery_candidate(record, evaluation_time=NOW)
    assert candidate.severe_risk is True
    assert candidate.severe_illiquidity is False
    assert all(item.status == EvidenceStatus.AVAILABLE for item in candidate.evidence)
    assert apply_discovery_v1([record], evaluation_time=NOW) == []
    for result in record["discovery_v1_lanes"].values():
        assert result["score"] > 75.0
        assert result["state"] == "REJECTED"
        assert result["retained"] is False
        assert result["warnings"] == ("SEVERE_RISK",)
        assert result["execution_state"] == before["decision_state"]
    for key, value in before.items():
        if key != "_discovery_v1_fundamental_analysis":
            assert record[key] == value
    assert record["technical_discovery_v2"] == before["discovery"]


@pytest.mark.parametrize("source", ("trade_plan", "main_prediction", "decision_engine"))
def test_real_risk_rejection_propagates_from_each_existing_audit_location(source):
    record = _strong_record()
    record["trade_plan"] = calculate_trade_plan(
        capital=100_000, risk_percent=1, entry_price=100, recent_swing_low=70, atr=2,
    )
    assert record["trade_plan"]["status"] == "REJECT"
    record = apply_decision_engine(record, catalyst_evidence=record["catalyst_evidence"])
    assert record["main_prediction"]["risk_gate"]["status"] == "REJECT"
    assert record["main_prediction"]["risk_gate"]["veto"] is True
    # Verify each existing representation independently; no invented risk keys.
    if source != "trade_plan":
        record.pop("trade_plan")
    if source != "main_prediction":
        record.pop("main_prediction")
    if source != "decision_engine":
        record.pop("decision_engine")
    _assert_rejected_without_execution_changes(record)


@pytest.mark.parametrize("reason", ("REJECT_TOO_WIDE", "ZERO_POSITION_SIZE"))
def test_v2_explicit_risk_failure_inside_wait_plan_cannot_be_rescued(reason):
    record = _strong_record()
    record["trade_plan"] = {
        "status": "WAIT_FOR_STRUCTURE", "reason": reason, "execution_state": "NO_VALID_SETUP",
    }
    record = apply_decision_engine(record, catalyst_evidence=record["catalyst_evidence"])
    _assert_rejected_without_execution_changes(record)


@pytest.mark.parametrize("source", ("record", "decision_engine"))
def test_authoritative_severe_fundamental_reason_cannot_be_rescued(source):
    record = _strong_record()
    record.update(decision_state="AVOID", execution_status="AVOID")
    decision = {"decision_state": "AVOID", "decision_reason": "SEVERE_FUNDAMENTAL_RISK"}
    if source == "record":
        record.update(decision)
    else:
        record["decision_engine"] = decision
    _assert_rejected_without_execution_changes(record)


@pytest.mark.parametrize("reason", (
    "NO_EXECUTABLE_SETUP", "COMPLETED_BREAKOUT_CONFIRMATION_REQUIRED",
    "UNRELIABLE_EXECUTION_VOLUME", "EXTENDED_DO_NOT_CHASE",
))
def test_wait_states_and_unreliable_volume_do_not_invent_severe_risk(reason):
    record = _strong_record()
    record["trade_plan"] = {"status": "WAIT_FOR_STRUCTURE", "reason": reason, "execution_state": "WATCH"}
    record = apply_decision_engine(record, catalyst_evidence=record["catalyst_evidence"])
    assert record["main_prediction"]["risk_gate"]["veto"] is True
    candidate = build_discovery_candidate(record, evaluation_time=NOW)
    assert candidate.severe_risk is False
    assert candidate.severe_illiquidity is False
    assert len(apply_discovery_v1([record], evaluation_time=NOW)) == 1
    assert record["decision_state"] == record["execution_status"] == "WATCH"


def test_missing_risk_evidence_does_not_invent_severe_risk_or_illiquidity():
    record = _strong_record()
    record.pop("trade_plan")
    record = apply_decision_engine(record, catalyst_evidence=record["catalyst_evidence"])
    assert record["main_prediction"]["risk_gate"]["veto"] is True
    candidate = build_discovery_candidate(record, evaluation_time=NOW)
    assert candidate.severe_risk is False
    assert candidate.severe_illiquidity is False
