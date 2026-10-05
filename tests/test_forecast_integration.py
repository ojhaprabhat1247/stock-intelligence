from copy import deepcopy
from dataclasses import asdict, replace
from datetime import timedelta
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
import pytest

from app.analysis.decision_engine import apply_decision_engine
from app.analysis.unified_catalyst import SourceBatch, aggregate_catalysts
from app.analysis.catalyst_engine import CatalystEvent
from app.forecasting.inputs import build_forecast_inputs, catalyst_evidence, news_evidence, volatility_from_scan_item
from app.forecasting.integration import apply_forecast
from app.forecasting.engine import analyze_forecast
from app.forecasting.models import ForecastHorizon
from tests.test_forecast_engine import NOW
from tests.test_valuation import history, period
from tests.test_valuation_integration import record as valuation_record


def record():
    value = valuation_record()
    technical = value["technical_v2"]
    technical.update(as_of=NOW.isoformat(), available_at=NOW.isoformat(), interval="1d",
        provenance={"availability_basis": "OBSERVED_VERSIONED"},
        context={"market": {"state": "UPTREND"}}, last_close=200.)
    technical["families"]["TREND_STRUCTURE"]["source_window"] = (NOW.isoformat(), NOW.isoformat())
    value["sector_classification"] = {"sector_id": "INDUSTRIAL", "source": "VERIFIED_FIXTURE",
        "observed_at": NOW.isoformat(), "available_at": NOW.isoformat()}
    return apply_decision_engine(value)


def result(value=None, **kwargs):
    return apply_forecast(value or record(), evaluation_time=NOW, history=history(), **kwargs)["forecast"]


@pytest.mark.parametrize("channel", ["MARKET_RS", "SECTOR_RS"])
@pytest.mark.parametrize("coverage,reliability", [(100., .5), (50., .25)])
@pytest.mark.parametrize("source", ["CHANNEL_METADATA", "RS_PAYLOAD"])
def test_rs_authoritative_coverage_and_confidence_enter_reliability_once(channel, coverage, reliability, source):
    value = record()
    accepted = value["decision_engine"]["channels"][channel]
    accepted["confidence"] = 50.
    if source == "CHANNEL_METADATA":
        accepted.setdefault("metadata", {})["coverage"] = coverage
    else:
        value[channel.lower()]["coverage"] = coverage
    before = deepcopy(value)
    inputs = build_forecast_inputs(value, evaluation_time=NOW, history=history())
    rs = next(e for e in inputs.evidence if e.channel == channel)
    assert rs.confidence == 50. and rs.coverage == coverage
    for horizon in analyze_forecast(inputs).values():
        audit = horizon.evidence_audit[channel]
        assert audit["freshness"] == 1.
        assert audit["reliability"] == pytest.approx(reliability)
        assert audit["coverage_contribution"] == pytest.approx(audit["configured_weight"] * coverage)
        assert not horizon.evidence_audit["LEADERSHIP"]["available"]
        probabilities = asdict(horizon.probability_estimate).values()
        assert all(0 <= p <= 1 for p in probabilities)
        assert sum(probabilities) == pytest.approx(1.)
    assert value == before


@pytest.mark.parametrize("channel", ["MARKET_RS", "SECTOR_RS"])
@pytest.mark.parametrize("explicit", [False, True])
def test_rs_confidence_change_does_not_change_input_or_reported_coverage(channel, explicit):
    value = record()
    accepted = value["decision_engine"]["channels"][channel]
    if explicit:
        accepted.setdefault("metadata", {})["coverage"] = 50.
    accepted["confidence"] = 25.
    a = analyze_forecast(build_forecast_inputs(value, evaluation_time=NOW, history=history()))
    accepted["confidence"] = 75.
    inputs = build_forecast_inputs(value, evaluation_time=NOW, history=history())
    assert next(e for e in inputs.evidence if e.channel == channel).coverage == (50. if explicit else 100.)
    b = analyze_forecast(inputs)
    for horizon in a:
        assert a[horizon].coverage == b[horizon].coverage
        assert a[horizon].evidence_audit[channel]["coverage_contribution"] == b[horizon].evidence_audit[channel]["coverage_contribution"]
        assert b[horizon].evidence_audit[channel]["reliability"] == pytest.approx(3 * a[horizon].evidence_audit[channel]["reliability"])


@pytest.mark.parametrize("channel", ["MARKET_RS", "SECTOR_RS"])
@pytest.mark.parametrize("count", [1, 2])
def test_partial_rs_periods_reduce_coverage_without_changing_confidence(channel, count):
    value = record()
    value["decision_engine"]["channels"][channel]["confidence"] = 50.
    full = build_forecast_inputs(value, evaluation_time=NOW, history=history())
    raw = value[channel.lower()]
    raw["periods"] = {k: raw["periods"][k] for k in ("1M", "3M")[:count]}
    partial = build_forecast_inputs(value, evaluation_time=NOW, history=history())
    a = next(e for e in full.evidence if e.channel == channel)
    b = next(e for e in partial.evidence if e.channel == channel)
    assert a.confidence == b.confidence == 50.
    assert a.coverage == 100. and b.coverage == pytest.approx(100. * count / 3)
    before, after = analyze_forecast(full), analyze_forecast(partial)
    for horizon in before:
        assert after[horizon].coverage < before[horizon].coverage
        assert after[horizon].evidence_audit[channel]["reliability"] == pytest.approx(.5 * count / 3)


@pytest.mark.parametrize("channel", ["MARKET_RS", "SECTOR_RS"])
def test_rs_coverage_change_preserves_confidence(channel):
    value = record()
    accepted = value["decision_engine"]["channels"][channel]
    accepted["confidence"] = 50.
    observations = []
    for coverage in (100., 50.):
        accepted.setdefault("metadata", {})["coverage"] = coverage
        inputs = build_forecast_inputs(value, evaluation_time=NOW)
        observations.append(next(e for e in inputs.evidence if e.channel == channel))
    assert [e.coverage for e in observations] == [100., 50.]
    assert [e.confidence for e in observations] == [50., 50.]


@pytest.mark.parametrize("channel", ["MARKET_RS", "SECTOR_RS"])
def test_rs_coverage_uses_v2_periods_when_record_payload_is_absent(channel):
    value = record()
    value["technical_v2"][channel.lower()] = value.pop(channel.lower())
    inputs = build_forecast_inputs(value, evaluation_time=NOW)
    assert next(e for e in inputs.evidence if e.channel == channel).coverage == 100.


@pytest.mark.parametrize("channel", ["MARKET_RS", "SECTOR_RS"])
@pytest.mark.parametrize("bad_period", [None, {}, {"relative_return": float("nan")},
    {"relative_return": float("inf")}, {"relative_return": True},
    {"relative_return": 5., "state": "UNAVAILABLE"}])
def test_invalid_rs_period_and_extra_period_cannot_inflate_coverage(channel, bad_period):
    value = record()
    raw = value[channel.lower()]
    raw["periods"]["6M"] = bad_period
    raw["periods"]["EXTRA"] = {"relative_return": 99.}
    inputs = build_forecast_inputs(value, evaluation_time=NOW)
    assert next(e for e in inputs.evidence if e.channel == channel).coverage == pytest.approx(200. / 3)


@pytest.mark.parametrize("channel", ["MARKET_RS", "SECTOR_RS"])
def test_no_rs_periods_cannot_use_confidence_as_coverage(channel):
    value = record()
    value[channel.lower()]["periods"] = {}
    value["decision_engine"]["channels"][channel]["confidence"] = 100.
    inputs = build_forecast_inputs(value, evaluation_time=NOW)
    rs = next(e for e in inputs.evidence if e.channel == channel)
    assert rs.confidence == 100. and rs.coverage == 0.
    assert all(not h.evidence_audit[channel]["available"] for h in analyze_forecast(inputs).values())


def test_technical_coverage_remains_authoritative_and_independent_of_confidence():
    value = record()
    value["technical_v2"]["technical_score"]["coverage"] = 80.
    value["decision_engine"]["channels"]["TECHNICAL"]["confidence"] = 50.
    inputs = build_forecast_inputs(value, evaluation_time=NOW)
    tech = next(e for e in inputs.evidence if e.channel == "TECHNICAL")
    assert tech.coverage == 80. and tech.confidence == 50.


@pytest.mark.parametrize("state", ["BLOCK", "NO_VALID_SETUP", "WAIT_FOR_PULLBACK", "WATCH", "AVOID"])
def test_forecast_cannot_create_buy_or_modify_execution_trade_plan_or_decision(state):
    source = record()
    source.update(decision_state=state, execution_status=state)
    source["trade_plan"] = {"status": "REJECT", "reason": "INVALID_RISK", "target1": 9999., "entry_price": 200., "stop_price": 195.}
    original = deepcopy(source)
    out = apply_forecast(source, evaluation_time=NOW, history=history())
    assert source == original and {k: out[k] for k in source} == original
    assert out["decision_state"] == state and set(out) - set(source) == {"forecast"}
    assert out["forecast"]["risk_context"]["execution_plan_levels"]["target1"] == 9999.
    assert all(s["return_range_pct"] is None for s in out["forecast"]["short_term"]["scenarios"])


@pytest.mark.parametrize("addition", ["TECH_INTERNALS", "RS_INTERNALS", "ROTATION", "YIELD", "LEADERSHIP", "LEGACY_FORECAST"])
def test_no_duplicate_votes_from_derived_or_reciprocal_fields(addition):
    source = record()
    baseline = result(source)
    if addition == "TECH_INTERNALS":
        source["technical_v2"]["families"]["MOMENTUM_ACCELERATION"] = {"score": 100., "confidence": 100.}
        source["technical_v2"]["families"]["BREAKOUT_BASE"] = {"score": 100.}
    elif addition == "RS_INTERNALS":
        source["technical_v2"]["families"]["RELATIVE_STRENGTH_LEADERSHIP"] = {
            "score": 100., "confidence": 100., "coverage": 100.}
        source["decision_engine"]["channels"]["LEADERSHIP"] = {
            "available": True, "score": 100., "confidence": 100., "state": "STRONG"}
    elif addition == "ROTATION":
        source["sector_rotation"] = {"score": 100., "state": "LEADING"}
    elif addition == "YIELD":
        source["earnings_yield"] = 900.
    elif addition == "LEADERSHIP":
        source.update(leader_score=100., leader={"score": 100.}, discovery={"score": 100.})
    else:
        source["decision_engine"]["forecasts"] = {"SHORT_TERM": {"bull_probability": 99.}}
    assert result(source) == baseline


def event(event_id="ORDER-1", *, results=False, published=NOW):
    return CatalystEvent(event_id, "RESULTS_BEAT" if results else "MAJOR_ORDER", "POSITIVE", 100., 100.,
        published, "OFFICIAL_FIXTURE", metadata={"symbol": "TEST", "publication_time_verified": True,
        "first_seen_at": published.isoformat(), "historical_replay_supported": True,
        "relationship": {"economic_event_id": event_id},
        **({"reused_financial_evidence": ["revenue", "profit"]} if results else {})})


def test_results_catalyst_not_reused_and_independent_catalyst_survives():
    independent = aggregate_catalysts((SourceBatch("NSE_ANNOUNCEMENT", (event(),)),), as_of=NOW)
    mixed = aggregate_catalysts((SourceBatch("NSE_ANNOUNCEMENT", (event(),)),
                                SourceBatch("RESULTS", (event("RESULTS-1", results=True),))), as_of=NOW)
    a = catalyst_evidence({"catalyst_evidence": independent.as_decision_evidence()}, NOW, "LIVE")
    b = catalyst_evidence({"catalyst_evidence": mixed.as_decision_evidence()}, NOW, "LIVE")
    assert a == b and a.score > 50 and a.fact_ids == ("ORDER-1",)
    only = aggregate_catalysts((SourceBatch("RESULTS", (event("R", results=True),)),), as_of=NOW)
    assert catalyst_evidence({"catalyst_evidence": only.as_decision_evidence()}, NOW, "LIVE").score is None


def test_future_catalyst_and_unverified_publication_cannot_enter():
    for change in ({"published_at": NOW + timedelta(days=1)}, {"metadata": {"publication_time_verified": False}}):
        value = aggregate_catalysts((SourceBatch("NSE_ANNOUNCEMENT", (replace(event(), **change),)),), as_of=NOW)
        assert catalyst_evidence({"catalyst_evidence": value.as_decision_evidence()}, NOW, "LIVE").score is None


def test_live_financial_future_period_is_filtered_before_channel_calculation():
    source = record()
    h = history()
    future = period("FY2027", "2026-04-01", "2027-03-31", eps=999., revenue=1e9, pat=1e8)
    a = apply_forecast(source, evaluation_time=NOW, history=h)["forecast"]
    b = apply_forecast(source, evaluation_time=NOW, history=replace(h, annual=h.annual + (future,)))["forecast"]
    assert a == b


def test_strict_replay_never_accesses_injected_current_history():
    class Forbidden:
        def __getattribute__(self, key):
            raise AssertionError("Current fundamentals touched during historical replay")
    value = apply_forecast(record(), evaluation_time=NOW, history=Forbidden(), mode="HISTORICAL_REPLAY")["forecast"]
    assert value["short_term"]["state"] != "UNAVAILABLE"
    assert value["long_term"]["state"] == "UNAVAILABLE"
    assert value["long_term"]["evidence_audit"]["SECTOR_RS"]["available"] is False
    assert value["long_term"]["evidence_audit"]["VALUATION"]["available"] is False


def test_unversioned_technical_cannot_claim_strict_replay_support():
    source = record()
    source["technical_v2"]["provenance"]["availability_basis"] = "ASSUMED_AT_BAR_CLOSE"
    assert result(source, mode="HISTORICAL_REPLAY")["short_term"]["state"] == "UNAVAILABLE"


def test_annual_display_valuation_and_fake_optional_score_remain_excluded():
    source = record()
    source["valuation"] = {"decision_eligible": False, "evaluation_time": NOW.isoformat(),
        "price_as_of": NOW.isoformat(), "coverage": 64., "metrics": {"pe": {"basis": "ANNUAL_REPORTED_FALLBACK", "value": 20.}}}
    source["valuation_evidence"] = {"available": True, "score": 80., "confidence": 100., "state": "REASONABLE"}
    output = result(source)
    assert not output["long_term"]["evidence_audit"]["VALUATION"]["available"]
    assert "ANNUAL_FALLBACK_VALUATION_LOWER_RELIABILITY" in output["long_term"]["warnings"]


@pytest.mark.parametrize("change", [{"sector_id": "UNKNOWN"}, {"available_at": (NOW + timedelta(seconds=1)).isoformat()}, {"observed_at": None}])
def test_unknown_or_future_classification_does_not_create_sector_evidence(change):
    source = record()
    source["sector_classification"].update(change)
    assert not result(source)["short_term"]["evidence_audit"]["SECTOR_RS"]["available"]


def news_payload(category="RATING_CREDIT", historical=False):
    horizons = {h.value: {"available": True, "score": 65., "confidence": 75., "state": "VALID_EVIDENCE",
        "metadata": {"event_ids": ["NEWS-1"], "coverage_confidence_cap": 50.}} for h in ForecastHorizon}
    item = {"published_at": NOW.isoformat(), "first_observed_at": NOW.isoformat(), "timestamp_trusted": True,
        "historical_version_available": historical,
        "claims": [{"economic_event_id": "NEWS-1", "category": category}]}
    return {"horizons": horizons, "metadata": {"evaluation_time": NOW.isoformat(), "production_suitable": True,
        "mode": "HISTORICAL_REPLAY" if historical else "LIVE",
        "items": [{"item": item, "claims": [{"economic_event_id": "NEWS-1", "included_as_evidence": True}]}]}}


def test_news_horizons_and_event_provenance_are_preserved():
    items = news_evidence({"news_evidence": news_payload()}, NOW, "LIVE")
    assert len(items) == 3 and all(i.score == 65. and i.coverage == 50. for i in items)
    assert {i.horizon for i in items} == set(ForecastHorizon)


@pytest.mark.parametrize("failure", ["RESULTS", "FUTURE", "NO_OBSERVATION", "SYNTHETIC", "REPLAY_CURRENT_ONLY", "MISSING_EVENT"])
def test_news_results_future_unproven_or_synthetic_evidence_fail_closed(failure):
    raw = news_payload("RESULTS" if failure == "RESULTS" else "RATING_CREDIT")
    meta = raw["metadata"]
    if failure == "FUTURE":
        meta["items"][0]["item"]["revision_at"] = (NOW + timedelta(seconds=1)).isoformat()
    if failure == "NO_OBSERVATION":
        meta["items"][0]["item"]["first_observed_at"] = None
    if failure == "SYNTHETIC":
        meta["production_suitable"] = False
    if failure == "MISSING_EVENT":
        meta["items"] = []
    items = news_evidence({"news_evidence": raw}, NOW, "HISTORICAL_REPLAY" if failure == "REPLAY_CURRENT_ONLY" else "LIVE")
    assert all(e.score is None for e in items)


def test_legacy_record_without_aware_time_has_explicit_unavailable_output():
    out = apply_forecast({"symbol": "TEST", "decision_state": "BLOCK"})
    assert out["decision_state"] == "BLOCK"
    assert out["forecast"]["evaluation_time"] is None and out["forecast"]["state"] == "UNAVAILABLE"
    for h in ("short_term", "medium_term", "long_term"):
        assert out["forecast"][h]["state"] == "UNAVAILABLE"
        assert len(out["forecast"][h]["scenarios"]) == 3


def test_volatility_uses_completed_scan_bars_and_future_rows_do_not_change_it(monkeypatch):
    from tests.test_technical_v2_engine import raw
    import pandas as pd
    monkeypatch.setattr("app.technical_v2.bars.is_trading_day", lambda d, e: d.weekday() < 5)
    monkeypatch.setattr("app.technical_v2.bars.get_special_session", lambda d, e: None)
    monkeypatch.setattr("app.technical_v2.bars.get_calendar", lambda e, y: {"verified": True})
    frame = raw(80)
    now = (frame.index[-1] + pd.Timedelta(hours=17)).tz_localize("Asia/Kolkata").to_pydatetime()
    item = {"stock_data": frame, "technical_options": {"bar_contract": {"interval": "1d", "convention": "SESSION_DATE", "mode": "LIVE", "evaluation_time": now}}}
    a = volatility_from_scan_item(item, now, "LIVE")
    assert a is not None and a.sample_count == 79 and a.daily_log_volatility > 0
    future = frame.iloc[-1:].copy()
    future.index = future.index + pd.Timedelta(days=30)
    future.Close = 1e9
    b = volatility_from_scan_item({**item, "stock_data": pd.concat([frame, future])}, now, "LIVE")
    assert a == b
    assert volatility_from_scan_item(item, now, "HISTORICAL_REPLAY") is None


@pytest.mark.parametrize("historical", [False, True])
def test_runner_adds_forecast_without_changing_decision_buckets_or_fetch_count(monkeypatch, historical):
    import app.analysis.market_scan_runner as runner
    from app.fundamentals.fundamental_engine import analyze_fundamentals
    source = record()
    monkeypatch.setattr(runner, "build_multi_stock_scan_inputs", lambda **kw: {
        "ready": [{"symbol": "TEST", "stock_data": object()}], "blocked": [], "ready_count": 1, "blocked_count": 0, "total_count": 1})
    monkeypatch.setattr(runner, "scan_multiple_stocks", lambda **kw: {
        "qualified": [], "watchlist": [deepcopy(source)], "rejected": [], "blocked": [], "analyzed_count": 1})
    calls = []
    class Service:
        def get(self, symbol):
            assert not historical
            calls.append(symbol)
            return SimpleNamespace(status="AVAILABLE", history=history(), analysis=analyze_fundamentals(history()))
    kwargs = dict(fundamental_service=Service(), use_fundamentals=True, current_time=NOW,
                  evaluation_mode="HISTORICAL_REPLAY" if historical else "LIVE")
    actual = runner.run_market_scan(["TEST"], 100000, 1, **kwargs)
    assert calls == ([] if historical else ["TEST"])
    row = (actual["qualified"] + actual["watchlist"] + actual["rejected"])[0]
    assert "forecast" in row and "_forecast_v1_history" not in row
    json.dumps(row["forecast"], allow_nan=False)
    def disabled(records, **kw):
        for r in records:
            r.pop("_forecast_v1_history", None)
    monkeypatch.setattr(runner, "apply_forecast_to_records", disabled)
    baseline = runner.run_market_scan(["TEST"], 100000, 1, **kwargs)
    for bucket in ("qualified", "watchlist", "rejected"):
        assert [{k: v for k, v in r.items() if k != "forecast"} for r in actual[bucket]] == baseline[bucket]


def test_protected_modules_byte_identical_to_committed_baseline():
    root = Path(__file__).resolve().parents[1]
    paths = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", "ec617d3", "app/technical_v2", "app/discovery",
        "app/valuation", "app/analysis/sector_rotation", "app/analysis/decision_engine.py", "app/analysis/risk_engine.py"], cwd=root).decode().splitlines()
    for path in paths:
        expected = subprocess.check_output(["git", "show", "ec617d3:" + path], cwd=root)
        assert (root / path).read_bytes().replace(b"\r\n", b"\n") == expected.replace(b"\r\n", b"\n")


def test_unavailable_service_cannot_smuggle_cached_history_into_forecast():
    from app.analysis.market_scan_runner import _apply_fundamentals
    class Service:
        def get(self, symbol):
            return SimpleNamespace(status="UNAVAILABLE", history=history(), analysis=None)
    scan = _apply_fundamentals({"qualified": [], "watchlist": [record()], "rejected": []}, Service(),
                              catalyst_as_of=NOW, evaluation_mode="LIVE")
    assert scan["watchlist"][0]["_forecast_v1_history"] is None
