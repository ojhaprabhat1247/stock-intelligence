from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

import app.analysis.market_scan_runner as runner
from app.discovery.engine import DiscoveryEngine
from app.discovery.evidence import business_evidence
from app.discovery.integration import apply_discovery_v1
from app.discovery.models import (
    DiscoveryCandidate,
    DiscoveryEvidence,
    DiscoveryLane,
    DiscoveryState,
    EvidenceFamily,
    EvidenceStatus,
)


NOW = datetime(2026, 9, 20, 10, 0, tzinfo=timezone.utc)


def _rs(returns=(0.12, 0.08, 0.03)):
    return {
        "periods": {
            key: {"relative_return": value}
            for key, value in zip(("1M", "3M", "6M"), returns, strict=True)
        },
        "acceleration": "IMPROVING",
    }


def _analysis():
    return SimpleNamespace(
        score=SimpleNamespace(
            cashflow_score=82.0,
            balance_sheet_score=76.0,
            profitability_score=84.0,
        ),
        source="OFFICIAL_TEST",
    )


def _record(symbol="AAA", *, technical_score=82.0, execution_state="WAIT"):
    return {
        "symbol": symbol,
        "decision": "WATCHLIST",
        "decision_state": execution_state,
        "execution_status": execution_state,
        "trade_plan": {"execution_state": execution_state},
        "technical_v2": {
            "as_of": NOW.isoformat(),
            "available_at": NOW.isoformat(),
            "technical_score": {"score": technical_score, "confidence": 90.0, "coverage": 90.0},
            # This deliberately differs from technical_score and embeds RS in
            # the real V2 engine.  V1 must preserve but never consume it.
            "discovery": {"score": 99.0, "confidence": 99.0, "coverage": 99.0},
        },
        "discovery": {"score": 88.0, "retained": True, "state": "EMERGING_LEADER"},
        "market_rs": _rs(),
        "sector_rs": _rs(),
        "fundamental": {
            "status": "AVAILABLE",
            "score": 78.0,
            "confidence": 90.0,
            "trajectory": "IMPROVING",
            "revenue_trend": "IMPROVING",
            "profit_trend": "IMPROVING",
            "cashflow_trend": "IMPROVING",
            "turnaround": False,
            "acceleration": False,
            "source": "OFFICIAL_TEST",
            "source_timestamp": NOW.isoformat(),
        },
        "_discovery_v1_fundamental_analysis": _analysis(),
        "catalyst_evidence": {
            "available": True,
            "score": 75.0,
            "confidence": 80.0,
            "metadata": {"as_of": NOW.isoformat()},
        },
    }


def _evidence(family, score, *, confidence=100.0):
    return DiscoveryEvidence(
        family=family,
        status=EvidenceStatus.AVAILABLE,
        score=score,
        confidence=confidence,
        quality=confidence,
        observed_at=NOW,
        available_at=NOW,
    )


def test_runner_wires_v1_without_repurposing_v2_contract(monkeypatch):
    record = _record()
    original_discovery = deepcopy(record["discovery"])

    monkeypatch.setattr(
        runner,
        "build_multi_stock_scan_inputs",
        lambda **_: {"ready": [{"symbol": "AAA", "stock_data": object(), "market_data": object(), "sector_data": object()}],
                     "blocked": [], "ready_count": 1, "blocked_count": 0, "total_count": 1},
    )
    monkeypatch.setattr(
        runner,
        "scan_multiple_stocks",
        lambda **_: {"qualified": [], "watchlist": [record], "rejected": [], "blocked": [],
                     "qualified_count": 0, "watchlist_count": 1, "rejected_count": 0,
                     "blocked_count": 0, "analyzed_count": 1, "total_count": 1},
    )
    monkeypatch.setattr(
        runner,
        "apply_decision_engine",
        lambda item, **_: {**item, "decision_state": "WAIT", "execution_status": "WAIT"},
    )

    output = runner.run_market_scan(["AAA"], 100_000, 1.0, current_time=NOW)
    decorated = output["watchlist"][0]

    assert decorated["discovery"] == original_discovery
    assert decorated["technical_discovery_v2"] == original_discovery
    assert decorated["discovery_v1"]["lane"] == "EMERGING_LEADER"
    assert set(decorated["discovery_v1_lanes"]) == {"SWING", "EMERGING_LEADER", "STRUCTURAL"}
    assert decorated["discovery_v1"]["evidence"]["TECHNICAL_EMERGENCE"]["score"] == 82.0
    assert decorated["discovery_v1"]["execution_state"] == "WAIT"
    assert decorated["decision_state"] == "WAIT"
    assert decorated["execution_status"] == "WAIT"
    assert decorated["trade_plan"]["execution_state"] == "WAIT"
    assert "_discovery_v1_fundamental_analysis" not in decorated
    assert output["discovery_candidates"][0]["symbol"] == "AAA"
    assert output["discovery_v1_candidates"][0]["symbol"] == "AAA"


def test_historical_fundamental_stage_never_calls_latest_service():
    class LatestOnlyService:
        def get(self, _symbol):
            raise AssertionError("latest fundamental service must not run in historical replay")

    result = runner._apply_fundamentals(
        {"qualified": [{"symbol": "AAA", "decision": "QUALIFIED"}], "watchlist": [], "rejected": []},
        LatestOnlyService(),
        evaluation_mode="HISTORICAL_REPLAY",
        catalyst_as_of=NOW,
    )

    record = result["watchlist"][0]
    assert record["fundamental"]["status"] == "UNAVAILABLE"
    assert record["fundamental"]["error"] == "HISTORICAL_AS_OF_FUNDAMENTALS_UNAVAILABLE"
    assert "_discovery_v1_fundamental_analysis" not in record


def test_v1_ranking_is_deterministic_and_input_order_independent():
    first = _record("BBB")
    second = _record("AAA")
    first_output = apply_discovery_v1([first, second], evaluation_time=NOW)
    second_output = apply_discovery_v1([_record("AAA"), _record("BBB")], evaluation_time=NOW)

    assert [item["symbol"] for item in first_output] == ["AAA", "BBB"]
    assert [item["rank"] for item in first_output] == [1, 2]
    assert first_output == second_output


def test_duplicate_evidence_family_is_rejected():
    item = _evidence(EvidenceFamily.MARKET_RS, 80)
    with pytest.raises(ValueError, match="Duplicate discovery evidence family"):
        DiscoveryCandidate("AAA", NOW, (item, item))


def test_weak_technical_core_cannot_be_rescued_by_supporting_evidence():
    candidate = DiscoveryCandidate(
        "AAA",
        NOW,
        tuple(
            _evidence(family, 0.0 if family == EvidenceFamily.TECHNICAL_EMERGENCE else 100.0)
            for family in EvidenceFamily
        ),
    )
    result = DiscoveryEngine().evaluate(candidate, lane=DiscoveryLane.EMERGING_LEADER)

    assert result.state == DiscoveryState.REJECTED
    assert not result.retained
    assert "WEAK_TECHNICAL_CORE" in result.warnings


def test_structural_lane_requires_business_core_before_promotion():
    candidate = DiscoveryCandidate(
        "AAA",
        NOW,
        tuple(
            _evidence(family, 95.0)
            for family in EvidenceFamily
            if family != EvidenceFamily.BUSINESS_TRAJECTORY
        ),
    )

    result = DiscoveryEngine().evaluate(candidate, lane=DiscoveryLane.STRUCTURAL)

    assert result.state == DiscoveryState.LOW_EVIDENCE
    assert result.retained
    assert "BUSINESS_CORE_UNAVAILABLE" in result.warnings


def test_new_listing_partial_evidence_remains_research_eligible():
    candidate = DiscoveryCandidate(
        "NEWCO",
        NOW,
        (
            _evidence(EvidenceFamily.TECHNICAL_EMERGENCE, 80.0),
            _evidence(EvidenceFamily.MARKET_RS, 75.0),
        ),
    )
    result = DiscoveryEngine().evaluate(candidate, lane=DiscoveryLane.EMERGING_LEADER)

    assert result.retained
    assert result.coverage < 100.0
    assert result.state not in {DiscoveryState.BLOCKED, DiscoveryState.REJECTED}


def test_revenue_only_improvement_is_penalized_by_profit_and_cashflow():
    evidence = business_evidence({
        "status": "AVAILABLE",
        "trajectory": "IMPROVING",
        "confidence": 100.0,
        "revenue_trend": "IMPROVING",
        "profit_trend": "DETERIORATING",
        "cashflow_trend": "DETERIORATING",
    })

    assert evidence.score == 60.0


def test_runner_import_has_no_provider_network_side_effect():
    result = subprocess.run(
        [sys.executable, "-c", "import app.analysis.market_scan_runner; print('ok')"],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert result.stdout.strip() == "ok"
    assert result.stderr == ""
