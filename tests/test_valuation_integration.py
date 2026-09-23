from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from app.analysis.decision_engine import HORIZON_WEIGHTS, build_decision_engine_result
from app.analysis.market_scan_runner import _apply_fundamentals, run_market_scan
from app.fundamentals.fundamental_engine import analyze_fundamentals
from app.valuation.integration import apply_valuation
from tests.test_decision_engine import _base_record
from tests.test_valuation import NOW, history


def record():
    value = _base_record()
    at = NOW - timedelta(days=1)
    value.update(reference_price=200., reference_price_source="LAST_CLOSE", last_close=200.,
        live_price=999., market_session="CLOSED", sector_rotation={"state": "LEADING"},
        technical_v2={"as_of": NOW.isoformat(), "available_at": NOW.isoformat(),
            "technical": {"bias": "BULLISH"}, "engine_version": "TECHNICAL_V2.0",
            "technical_score": {"score": 80., "confidence": 100., "coverage": 100.},
            "families": {"TREND_STRUCTURE": {"source_window": (at.isoformat(), at.isoformat())}}})
    return value


def service_result():
    h = history()
    return SimpleNamespace(status="AVAILABLE", history=h, analysis=analyze_fundamentals(h))


def test_scan_reference_price_used_not_entry_price_or_unrelated_live_price():
    output = apply_valuation(record(), service_result(), evaluation_time=NOW)
    assert output["valuation"]["metrics"]["pe"]["value"] == 20
    assert output["valuation"]["price"]["value"] == 200
    assert output["valuation"]["price_as_of"] == (NOW - timedelta(days=1)).isoformat()
    assert output["entry_price"] == 100


@pytest.mark.parametrize("age,valid", [(0, True), (30, True), (31, False), (-1, False)])
def test_live_reference_reuses_verified_quote_and_exact_freshness(age, valid):
    source = record()
    source.update(reference_price=210., live_price=210., reference_price_source="LIVE_PRICE", market_session="OPEN")
    result = apply_valuation(source, service_result(), evaluation_time=NOW,
        price_context={"live_quote_verified": True, "live_quote_at": NOW - timedelta(seconds=age)})
    assert result["valuation_evidence"]["available"] is valid
    if valid:
        assert result["valuation"]["metrics"]["pe"]["value"] == 21


def test_missing_or_mismatched_reference_fails_gracefully():
    for changes in ({"reference_price": None}, {"reference_price": 201.},
                    {"market_session": "OPEN"}, {"reference_price_source": "LIVE_PRICE"}):
        result = apply_valuation({**record(), **changes}, service_result(), evaluation_time=NOW)
        assert result["valuation_evidence"]["available"] is False


def test_enrichment_changes_no_technical_sector_risk_or_execution_fields():
    original = record()
    before = deepcopy(original)
    result = apply_valuation(original, service_result(), evaluation_time=NOW)
    assert original == before
    assert {key: result[key] for key in original} == original
    assert set(result) - set(original) == {"valuation", "valuation_evidence"}


def test_reserved_decision_channel_populated_with_existing_horizon_weights():
    original = record()
    enriched = apply_valuation(original, service_result(), evaluation_time=NOW)
    baseline = build_decision_engine_result(original)
    result = build_decision_engine_result(enriched, valuation_evidence=enriched["valuation_evidence"])
    assert result["channels"]["VALUATION"]["available"]
    assert result["channels"]["VALUATION"]["veto"] is False
    for horizon, weight in (("SHORT_TERM", 0.), ("MEDIUM_TERM", .02), ("LONG_TERM", .1)):
        assert HORIZON_WEIGHTS[horizon]["VALUATION"] == weight
    for key in ("score", "confidence", "evidence_coverage", "outlook"):
        assert result["main_prediction"]["short_term"][key] == baseline["main_prediction"]["short_term"][key]
    assert result["forecasts"]["SHORT_TERM"]["channel_audit"]["VALUATION"]["directional_contribution"] == 0


def test_missing_valuation_has_identical_decision_behavior_and_no_fake_neutral():
    original = record()
    enriched = apply_valuation(original, None, evaluation_time=NOW)
    expected = build_decision_engine_result(original)
    actual = build_decision_engine_result(enriched, valuation_evidence=enriched["valuation_evidence"])
    assert actual == expected
    assert actual["channels"]["VALUATION"]["score"] is None


@pytest.mark.parametrize("price", [50., 1500.])
def test_valuation_never_rescues_risk_veto_or_becomes_automatic_rejection(price):
    original = record()
    original.update(reference_price=price, last_close=price)
    enriched = apply_valuation(original, service_result(), evaluation_time=NOW)
    result = build_decision_engine_result(enriched, valuation_evidence=enriched["valuation_evidence"])
    assert result["channels"]["VALUATION"]["veto"] is False
    assert result["decision_state"] != "AVOID"
    original["trade_plan"] = {"status": "REJECT", "reason": "INVALID_STOP", "execution_state": "AVOID"}
    enriched = apply_valuation(original, service_result(), evaluation_time=NOW)
    result = build_decision_engine_result(enriched, valuation_evidence=enriched["valuation_evidence"])
    assert result["decision_state"] in {"AVOID", "NO_VALID_SETUP", "BLOCK"}


def test_discovery_receives_no_seventh_family_or_additive_valuation_vote():
    from app.discovery.integration import build_discovery_candidate
    from app.discovery.engine import DiscoveryEngine
    from app.discovery.models import DiscoveryLane
    original = record()
    enriched = apply_valuation(original, service_result(), evaluation_time=NOW)
    a = build_discovery_candidate(original, evaluation_time=NOW)
    b = build_discovery_candidate(enriched, evaluation_time=NOW)
    assert a == b and len(a.evidence) == 6
    for lane in DiscoveryLane:
        assert DiscoveryEngine().evaluate(a, lane=lane) == DiscoveryEngine().evaluate(b, lane=lane)


def test_historical_runner_never_calls_current_fundamental_service():
    class Forbidden:
        def get(self, symbol):
            pytest.fail("Current financial service called during historical replay")
    result = _apply_fundamentals({"qualified": [], "watchlist": [record()], "rejected": []},
        Forbidden(), evaluation_mode="HISTORICAL_REPLAY", catalyst_as_of=NOW)
    value = result["watchlist"][0]
    assert value["valuation"]["unavailable_reasons"] == ["HISTORICAL_AS_OF_FUNDAMENTALS_UNAVAILABLE"]
    assert value["valuation_evidence"]["score"] is None


def test_actual_runner_wires_valuation_before_decision_and_isolates_missing_history(monkeypatch):
    import app.analysis.market_scan_runner as runner
    good, bad = record(), {**record(), "symbol": "BAD"}
    monkeypatch.setattr(runner, "build_multi_stock_scan_inputs", lambda **kwargs: {
        "ready": [{"symbol": symbol, "stock_data": object()} for symbol in ("TEST", "BAD")],
        "blocked": [], "ready_count": 2, "blocked_count": 0, "total_count": 2})
    monkeypatch.setattr(runner, "scan_multiple_stocks", lambda **kwargs: {
        "qualified": [], "watchlist": [good, bad], "rejected": [], "blocked": [],
        "analyzed_count": 2, "qualified_count": 0, "watchlist_count": 2, "rejected_count": 0})
    class Service:
        def get(self, symbol):
            return service_result() if symbol == "TEST" else SimpleNamespace(status="UNAVAILABLE")
    output = run_market_scan(["TEST", "BAD"], 100000, 1, use_fundamentals=True,
        fundamental_service=Service(), current_time=NOW, evaluation_mode="LIVE")
    records = output["qualified"] + output["watchlist"] + output["rejected"]
    assert len(records) == 2
    for item in records:
        assert item["decision_engine"]["channels"]["VALUATION"]["available"] is (item["symbol"] == "TEST")
        assert "_discovery_v1_fundamental_analysis" not in item


def test_accepted_scoring_and_sector_modules_unchanged_from_baseline():
    root = Path(__file__).resolve().parents[1]
    for path in ("app/analysis/decision_engine.py", "app/discovery/engine.py", "app/discovery/scoring.py",
                 "app/technical_v2/engine.py", "app/technical_v2/adapter.py", "app/analysis/sector_rotation/adapter.py"):
        expected = subprocess.check_output(["git", "show", "c08b04d:" + path], cwd=root)
        assert (root / path).read_bytes().replace(b"\r\n", b"\n") == expected.replace(b"\r\n", b"\n")


@pytest.mark.parametrize("scenario", ["ANNUAL_UNRECONCILED", "BANK", "NBFC", "UNKNOWN"])
def test_ineligible_display_valuation_cannot_contribute_to_decision(scenario):
    from app.fundamentals.models import CompanyFinancialType
    h = (history(quarters=False) if scenario == "ANNUAL_UNRECONCILED"
         else replace(history(), company_type=CompanyFinancialType(scenario)))
    service = SimpleNamespace(status="AVAILABLE", history=h)
    source = record()
    enriched = apply_valuation(source, service, evaluation_time=NOW)
    assert enriched["valuation"]["metrics"]["pe"]["value"] == 20
    assert enriched["valuation_evidence"]["available"] is False
    expected = build_decision_engine_result(source)
    actual = build_decision_engine_result(enriched, valuation_evidence=enriched["valuation_evidence"])
    assert actual["channels"]["VALUATION"]["score"] is None
    for horizon in ("SHORT_TERM", "MEDIUM_TERM", "LONG_TERM"):
        assert actual["forecasts"][horizon]["channel_audit"]["VALUATION"]["directional_contribution"] == 0
    for horizon in ("short_term", "medium_term", "long_term"):
        for key in ("score", "confidence", "evidence_coverage", "outlook"):
            assert actual["main_prediction"][horizon][key] == expected["main_prediction"][horizon][key]
