from dataclasses import replace
from datetime import timedelta

import pytest

from app.analysis.decision_engine import (DecisionChannel, HORIZON_WEIGHTS, _build_horizon_forecast,
    _optional_channel, build_decision_engine_result)
from app.analysis.unified_catalyst import UnifiedCatalystService
from app.catalysts.schemas import RawAnnouncement
from app.news.models import CatalystCoverage, CatalystFact
from app.news.providers import DevelopmentNewsProvider
from app.news.service import NewsService, apply_news_overlay
from test_news_intelligence import NOW, REGISTRY, IDENTITY, analyze, claim, item, projection
from test_decision_precision import evidence, decide


def test_one_news_channel_short_only_never_falls_back_to_scalar():
    news = analyze(item()).as_decision_evidence()
    news.update(score=100, confidence=100)  # Intentionally conflicting legacy scalar.
    result = build_decision_engine_result({}, news_evidence=news)
    assert sum(name == "NEWS" for name in result["channels"]) == 1
    for horizon, expected in (("SHORT_TERM", .25), ("MEDIUM_TERM", 0), ("LONG_TERM", 0)):
        audit = result["forecasts"][horizon]["channel_audit"]["NEWS"]
        assert audit["directional_contribution"] == expected
    assert result["independent_predictions"]["news"]["outlook"] == "HORIZON_SPECIFIC"


def test_legacy_scalar_and_positional_evidence_behavior_preserved():
    scalar = {"available": True, "score": 80, "confidence": 50, "state": "VALID"}
    result = build_decision_engine_result({}, news_evidence=scalar)
    for h, weight in zip(HORIZON_WEIGHTS, (.02, .02, .01)):
        audit = result["forecasts"][h]["channel_audit"]["NEWS"]
        assert audit["configured_weight"] == weight
        assert audit["directional_contribution"] == pytest.approx(weight * 15)
    assert DecisionChannel("NEWS", 50, "VALID", 100, True, True).veto is True


@pytest.mark.parametrize("horizon", ["SHORT_TERM", "MEDIUM_TERM", "LONG_TERM"])
def test_missing_or_zero_confidence_news_does_not_redistribute(horizon):
    channels, _ = evidence(60)
    baseline = _build_horizon_forecast(horizon, channels)
    channels["NEWS"] = _optional_channel("NEWS", {"horizons": {}})
    missing = _build_horizon_forecast(horizon, channels)
    weight = HORIZON_WEIGHTS[horizon]["NEWS"]
    assert missing.score == pytest.approx(baseline.score - 10 * weight)
    channels["NEWS"] = _optional_channel("NEWS", {"horizons": {horizon: {
        "score": 100, "confidence": 0, "available": True}}})
    zero = _build_horizon_forecast(horizon, channels)
    assert zero.score == missing.score


@pytest.mark.parametrize("gate", ["risk", "technical", "data"])
def test_bullish_news_cannot_bypass_existing_action_gates(gate):
    channels, _ = evidence(80)
    channels["NEWS"] = _optional_channel("NEWS", {"horizons": {
        h: {"available": True, "score": 100, "confidence": 100} for h in HORIZON_WEIGHTS}})
    if gate == "risk":
        channels["RISK"] = replace(channels["RISK"], veto=True, state="INVALID")
    elif gate == "technical":
        channels["TECHNICAL"] = replace(channels["TECHNICAL"], state="BEARISH", score=0)
    else:
        channels["RISK"] = replace(channels["RISK"], veto=True, state="BLOCKED")
    forecasts = {h: _build_horizon_forecast(h, channels) for h in HORIZON_WEIGHTS}
    assert decide(channels, forecasts) != "BUY_READY"


def test_negative_news_reduces_only_corresponding_horizon():
    positive = build_decision_engine_result({}, news_evidence=analyze(item()).as_decision_evidence())
    negative = build_decision_engine_result({}, news_evidence=analyze(
        item(claims=(claim(effect="OPERATIONS_HALTED"),))).as_decision_evidence())
    assert negative["forecasts"]["SHORT_TERM"]["score"] < positive["forecasts"]["SHORT_TERM"]["score"]
    assert negative["forecasts"]["LONG_TERM"] == positive["forecasts"]["LONG_TERM"]


def test_catalyst_media_duplicate_does_not_inflate_decision():
    catalyst = {"available": True, "score": 80, "confidence": 100, "state": "VALID"}
    coverage = CatalystCoverage((CatalystFact("event-1", IDENTITY.company_id, NOW, NOW),))
    news = analyze(item(), catalyst_coverage=coverage)
    absent = build_decision_engine_result({}, catalyst_evidence=catalyst)
    duplicate = build_decision_engine_result({}, catalyst_evidence=catalyst,
                                            news_evidence=news.as_decision_evidence())
    assert duplicate["forecasts"] == absent["forecasts"]


class Announcements:
    def __init__(self):
        self.calls = 0
    def get(self, symbol):
        self.calls += 1
        return [RawAnnouncement(symbol, "NSE", "Bagging/Receiving of orders/contracts",
            NOW - timedelta(days=1), description="Received order worth Rs 500 crore", exchange_reference="fixture-ref")]


def test_explicit_live_clock_keeps_catalyst_retrieval_and_news_enabled():
    provider = Announcements()
    catalyst = UnifiedCatalystService(provider).analyze("BEL", mode="LIVE", evaluation_time=NOW)
    assert provider.calls == 1 and catalyst.available
    news = NewsService((DevelopmentNewsProvider((item(),)),), REGISTRY).analyze(
        "BEL", evaluation_time=NOW, mode="LIVE", catalyst_evidence=catalyst.as_decision_evidence())
    assert news.horizons["SHORT_TERM"]["available"]


def test_real_catalyst_bridge_suppresses_live_official_reference_without_first_seen():
    catalyst = UnifiedCatalystService(Announcements()).analyze("BEL", mode="LIVE", evaluation_time=NOW)
    duplicate = item(claims=(claim(official_reference="fixture-ref"),))
    result = NewsService((DevelopmentNewsProvider((duplicate,)),), REGISTRY).analyze(
        "BEL", evaluation_time=NOW, mode="LIVE", catalyst_evidence=catalyst.as_decision_evidence())
    assert result.state == "ONLY_CATALYST_OVERLAP"
    assert not result.horizons["SHORT_TERM"]["available"]


def test_explicit_replay_cannot_retrieve_live_catalyst_or_current_news_body():
    provider = Announcements()
    catalyst = UnifiedCatalystService(provider).analyze("BEL", mode="HISTORICAL_REPLAY", evaluation_time=NOW)
    assert provider.calls == 0 and not catalyst.available
    revised = item(updated_at=NOW + timedelta(hours=1))
    news = NewsService((DevelopmentNewsProvider((item(), revised)),), REGISTRY).analyze(
        "BEL", evaluation_time=NOW, mode="HISTORICAL_REPLAY", catalyst_evidence=catalyst.as_decision_evidence())
    assert projection(news) == projection(NewsService((DevelopmentNewsProvider((item(),)),), REGISTRY).analyze(
        "BEL", evaluation_time=NOW, mode="HISTORICAL_REPLAY"))


def test_legacy_as_of_still_means_replay():
    provider = Announcements()
    assert not UnifiedCatalystService(provider).analyze("BEL", as_of=NOW).available
    assert provider.calls == 0
    with pytest.raises(ValueError):
        UnifiedCatalystService(provider).analyze("BEL", as_of=NOW, mode="LIVE")


def test_scan_overlay_budget_is_explicit_and_does_not_touch_blocked():
    service = NewsService((DevelopmentNewsProvider((item(),)),), REGISTRY)
    records = {"qualified": [{"symbol": "BEL"} for _ in range(51)], "blocked": [{"symbol": "BEL"}]}
    apply_news_overlay(records, service, evaluation_time=NOW)
    assert records["qualified"][50]["news_evidence"]["state"] == "SCAN_BUDGET_EXHAUSTED"
    assert "news_evidence" not in records["blocked"][0]


def test_confirmation_of_unverified_claim_replaces_rumor():
    rumor = item(published_at=NOW-timedelta(hours=1), claims=(claim(verification="UNVERIFIED"),))
    confirmation = item(item_id="confirmed", title="Primary confirmation", claims=(claim(
        economic_event_id="confirmed", relationship="CONFIRMS", target_event_id="event-1"),))
    result = analyze(rumor, confirmation)
    assert result.metadata["effective_event_count"] == 1
    assert result.horizons["SHORT_TERM"]["score"] == 62.5


@pytest.mark.parametrize("mode", ["LIVE", "HISTORICAL_REPLAY"])
def test_market_scan_uses_explicit_mode_for_both_services(monkeypatch, mode):
    import app.analysis.market_scan_runner as runner
    from test_market_scan_runner import make_data
    data = make_data()
    monkeypatch.setattr(runner, "build_multi_stock_scan_inputs", lambda **kwargs: {
        "ready": [{"symbol": "BEL", "stock_data": data, "market_data": data, "sector_data": data}],
        "blocked": [], "ready_count": 1, "blocked_count": 0, "total_count": 1})
    monkeypatch.setattr(runner, "scan_multiple_stocks", lambda **kwargs: {
        "qualified": [{"symbol": "BEL", "decision": "QUALIFIED"}], "watchlist": [], "rejected": [],
        "blocked": [], "qualified_count": 1, "watchlist_count": 0, "rejected_count": 0,
        "blocked_count": 0, "analyzed_count": 1, "total_count": 1})
    provider = Announcements()
    news = NewsService((DevelopmentNewsProvider((item(),)),), REGISTRY)
    output = runner.run_market_scan(symbols=["BEL"], capital=100000, risk_percent=.5,
        current_time=NOW, evaluation_mode=mode, use_announcements=True,
        catalyst_service=UnifiedCatalystService(provider), news_service=news)
    record = output["qualified"][0]
    assert provider.calls == (1 if mode == "LIVE" else 0)
    assert record["news_evidence"]["metadata"]["mode"] == mode
    assert record["decision_engine"]["forecasts"]["SHORT_TERM"]["channel_audit"]["NEWS"]["directional_contribution"] > 0
    assert record["catalyst_evidence"]["available"] is (mode == "LIVE")


def test_news_data_block_preserved_in_public_result():
    result = build_decision_engine_result({"blocked": True}, news_evidence=analyze(item()).as_decision_evidence())
    assert result["decision_state"] == "BLOCK"


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), {}, [], True, "100", 10**1000])
def test_malformed_horizon_score_fails_closed(bad):
    result = build_decision_engine_result({}, news_evidence={"score": 100, "horizons": {
        "SHORT_TERM": {"available": True, "score": bad, "confidence": 100}}})
    assert result["forecasts"]["SHORT_TERM"]["channel_audit"]["NEWS"]["directional_contribution"] == 0
    assert result["channels"]["NEWS"]["available"] is False
