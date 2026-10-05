from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import pytest
from app.forecasting import ForecastEvidence, ForecastInputs, ForecastHorizon, analyze_forecast, forecast_output
from app.forecasting.models import ForecastRegime, ForecastVolatility
from app.forecasting.policy import WEIGHTS, BUSINESS

NOW = datetime(2026, 9, 24, 8, tzinfo=timezone.utc)


def evidence(channel, score=80., **changes):
    value = ForecastEvidence(channel, score, 100., 100., 100., NOW, NOW, "VERIFIED_FIXTURE", True, state="AVAILABLE")
    return replace(value, **changes)


def inputs(**changes):
    value = ForecastInputs("TEST", NOW, tuple(evidence(c) for c in WEIGHTS["SHORT_TERM"] if c != "LEADERSHIP"),
        volatility=ForecastVolatility(.02, 126, NOW, NOW, "COMPLETED_FIXTURE_BARS", True),
        regime=ForecastRegime("UPTREND", NOW, NOW, "BENCHMARK_FIXTURE", True),
        reference={"value": 100., "as_of": NOW, "available_at": NOW, "source": "LAST_CLOSE"})
    return replace(value, **changes)


def scores(value):
    return {h: (r.directional_score, r.probability_estimate, r.confidence, r.coverage) for h, r in analyze_forecast(value).items()}


def change_channels(value, names, **changes):
    return replace(value, evidence=tuple(replace(e, **changes) if e.channel in names else e for e in value.evidence))


def test_deterministic_order_invariant_and_json_serializable():
    value = inputs()
    a = forecast_output(value, analyze_forecast(value))
    b = forecast_output(replace(value, evidence=tuple(reversed(value.evidence))), analyze_forecast(value))
    assert a == b and a["execution_authority"] is False
    json.dumps(a, allow_nan=False)
    for h in ("short_term", "medium_term", "long_term"):
        assert sum(a[h]["display_percent"].values()) == 100
        assert a[h]["calibration_status"] == "HEURISTIC_PRIOR"
        assert a[h]["evaluation_contract"]["labels_observed"] is False


@pytest.mark.parametrize("horizon", list(ForecastHorizon))
def test_exact_fixed_weights_no_redistribution_and_no_leadership_vote(horizon):
    h = horizon.value.lower()
    assert sum(WEIGHTS[horizon.value].values()) == pytest.approx(1.)
    full = analyze_forecast(inputs())[h]
    missing = analyze_forecast(replace(inputs(), evidence=tuple(e for e in inputs().evidence if e.channel != "NEWS")))[h]
    assert full.coverage - missing.coverage == pytest.approx(WEIGHTS[horizon.value]["NEWS"] * 100)
    assert missing.confidence < full.confidence
    for name in WEIGHTS[horizon.value]:
        if name != "NEWS":
            assert missing.evidence_audit[name]["directional_contribution"] == full.evidence_audit[name]["directional_contribution"]
    with_leader = replace(inputs(), evidence=inputs().evidence + (evidence("LEADERSHIP", 100),))
    assert scores(with_leader) == scores(inputs())


@pytest.mark.parametrize("tech,business", [(95., 10.), (10., 95.)])
def test_horizon_divergence_and_conflicts(tech, business):
    value = change_channels(inputs(), {"TECHNICAL", "MARKET_RS", "SECTOR_RS"}, score=tech)
    value = change_channels(value, BUSINESS | {"VALUATION"}, score=business)
    r = analyze_forecast(value)
    assert (r["short_term"].directional_score > r["long_term"].directional_score) is (tech > business)
    assert r["medium_term"].conflicts and r["long_term"].confidence_components["conflict_ratio"] > 0
    output = forecast_output(value, r)
    assert output["horizon_alignment"] == "DIVERGENT" and output["divergence_reason"]


def test_conflicts_reduce_confidence():
    aligned = analyze_forecast(inputs())["medium_term"]
    conflicting = analyze_forecast(change_channels(inputs(), BUSINESS, score=20.))["medium_term"]
    assert conflicting.confidence < aligned.confidence


def test_valuation_long_term_weight_and_business_conditioned_score_respected():
    neutral = change_channels(inputs(), {"VALUATION"}, score=50.)
    premium = change_channels(neutral, {"VALUATION"}, score=60., state="PREMIUM_JUSTIFIED")
    trap = change_channels(neutral, {"VALUATION"}, score=20., state="VALUE_TRAP_RISK")
    a, b, c = analyze_forecast(neutral), analyze_forecast(premium), analyze_forecast(trap)
    assert a["short_term"].directional_score == b["short_term"].directional_score == c["short_term"].directional_score
    assert b["long_term"].directional_score - a["long_term"].directional_score > b["medium_term"].directional_score - a["medium_term"].directional_score
    assert c["long_term"].directional_score < a["long_term"].directional_score < b["long_term"].directional_score


def test_fresh_catalyst_support_larger_short_medium_than_long_and_decay():
    a = analyze_forecast(change_channels(inputs(), {"CATALYST"}, score=50.))
    b = analyze_forecast(change_channels(inputs(), {"CATALYST"}, score=100.))
    deltas = {h: b[h].directional_score - a[h].directional_score for h in a}
    assert deltas["short_term"] > deltas["long_term"] and deltas["medium_term"] > deltas["long_term"]
    old = analyze_forecast(change_channels(inputs(), {"CATALYST"}, observed_at=NOW - timedelta(days=30)))
    assert old["short_term"].confidence < analyze_forecast(inputs())["short_term"].confidence


@pytest.mark.parametrize("channel", ["TECHNICAL", "SECTOR_RS", "VALUATION", *sorted(BUSINESS)])
def test_missing_evidence_reduces_coverage_and_cannot_become_neutral_vote(channel):
    value = replace(inputs(), evidence=tuple(e for e in inputs().evidence if e.channel != channel))
    result = analyze_forecast(value)
    for h, item in result.items():
        assert item.evidence_audit[channel]["available"] is False
        assert item.evidence_audit[channel]["raw_score"] is None
        assert item.coverage <= analyze_forecast(inputs())[h].coverage
    if channel == "TECHNICAL":
        assert result["short_term"].state == "UNAVAILABLE"


def test_no_business_means_long_unavailable_and_new_listing_can_have_partial_forecast():
    value = replace(inputs(), evidence=(evidence("TECHNICAL", 90., coverage=60.),), volatility=None)
    result = analyze_forecast(value)
    assert result["short_term"].state != "UNAVAILABLE" and result["short_term"].coverage == 18
    assert result["long_term"].state == "UNAVAILABLE"
    assert result["short_term"].confidence < analyze_forecast(inputs())["short_term"].confidence
    assert forecast_output(value, result)["horizon_alignment"] == "PARTIAL"


def test_all_missing_unavailable_not_fake_neutral_distribution():
    for value in analyze_forecast(inputs(evidence=())).values():
        assert value.state == "UNAVAILABLE" and value.probability_estimate is None
        assert value.directional_score is None and value.confidence == value.coverage == 0


@pytest.mark.parametrize("field,value", [("score", float("nan")), ("score", True), ("confidence", 101.),
    ("coverage", -1.), ("source_quality", 0.), ("source", None), ("observed_at", None),
    ("observed_at", NOW.replace(tzinfo=None)), ("available_at", NOW + timedelta(seconds=1)),
    ("observed_at", NOW + timedelta(seconds=1)), ("available_at", NOW - timedelta(seconds=1))])
def test_invalid_future_or_unproven_evidence_excluded(field, value):
    r = analyze_forecast(change_channels(inputs(), {"TECHNICAL"}, **{field: value}))["short_term"]
    assert r.state == "UNAVAILABLE" and not r.evidence_audit["TECHNICAL"]["available"]


def test_future_item_cannot_change_eligible_direction_or_probability():
    base = replace(inputs(), evidence=tuple(e for e in inputs().evidence if e.channel != "NEWS"))
    future = evidence("NEWS", 100., available_at=NOW + timedelta(seconds=1))
    assert scores(base) == scores(replace(base, evidence=base.evidence + (future,)))


def test_strict_replay_excludes_current_business_valuation_sector_even_if_claimed_historical():
    r = analyze_forecast(inputs(mode="HISTORICAL_REPLAY"))
    for item in r.values():
        for channel in BUSINESS | {"VALUATION", "SECTOR_RS"}:
            assert not item.evidence_audit[channel]["available"]
    assert r["long_term"].state == "UNAVAILABLE"
    unversioned = change_channels(inputs(mode="HISTORICAL_REPLAY"), {"TECHNICAL"}, historical_supported=False)
    assert analyze_forecast(unversioned)["short_term"].state == "UNAVAILABLE"


def test_stale_evidence_and_freshness_reduction():
    a = analyze_forecast(inputs())["short_term"]
    b = analyze_forecast(change_channels(inputs(), {"TECHNICAL"}, observed_at=NOW - timedelta(days=3)))["short_term"]
    c = analyze_forecast(change_channels(inputs(), {"TECHNICAL"}, observed_at=NOW - timedelta(days=8)))["short_term"]
    assert b.confidence < a.confidence and c.state == "UNAVAILABLE"
    assert c.evidence_audit["TECHNICAL"]["reason"] == "STALE_EVIDENCE"


def test_duplicate_channels_rejected_and_cross_channel_fact_counted_once():
    with pytest.raises(ValueError, match="Duplicate"):
        inputs(evidence=(evidence("TECHNICAL"), evidence("TECHNICAL")))
    value = change_channels(inputs(), {"CATALYST", "NEWS"}, fact_ids=("EVENT-1",))
    for item in analyze_forecast(value).values():
        assert item.evidence_audit["CATALYST"]["available"]
        assert item.evidence_audit["NEWS"]["reason"] == "DUPLICATE_FACT_OWNERSHIP"


def test_horizon_news_contract_never_falls_back_to_scalar():
    base = replace(inputs(), evidence=tuple(e for e in inputs().evidence if e.channel != "NEWS"))
    value = replace(base, evidence=base.evidence + (evidence("NEWS", 100.),
        evidence("NEWS", 20., horizon=ForecastHorizon.SHORT_TERM)))
    result = analyze_forecast(value)
    assert result["short_term"].evidence_audit["NEWS"]["raw_score"] == 20
    assert not result["long_term"].evidence_audit["NEWS"]["available"]


@pytest.mark.parametrize("risk", [True, False])
def test_risk_only_changes_confidence_context_never_execution(risk):
    context = {"veto": risk, "execution_state": "BLOCK", "trade_plan_status": "REJECT",
               "observed_at": NOW, "available_at": NOW}
    original = dict(context)
    value = inputs(risk_context=context)
    result = analyze_forecast(value)
    assert result["short_term"].directional_score == analyze_forecast(inputs())["short_term"].directional_score
    assert context == original
    assert forecast_output(value, result)["risk_context"]["execution_state"] == "BLOCK"


@pytest.mark.parametrize("state", ["DOWNTREND", "TRANSITION", "UNAVAILABLE"])
def test_regime_modulates_reliability_without_overwriting_direction(state):
    a = analyze_forecast(inputs())["short_term"]
    b = analyze_forecast(inputs(regime=replace(inputs().regime, state=state)))["short_term"]
    assert b.directional_score == a.directional_score and b.confidence < a.confidence


def test_future_regime_is_unavailable():
    a = inputs(regime=replace(inputs().regime, available_at=NOW + timedelta(seconds=1)))
    assert scores(a) == scores(inputs(regime=None))


@pytest.mark.parametrize("v", [None, ForecastVolatility(float("nan"), 126, NOW, NOW, "BAD"),
    ForecastVolatility(.02, 126, NOW, NOW + timedelta(seconds=1), "BAD"),
    ForecastVolatility(.02, 126, NOW - timedelta(days=8), NOW, "STALE")])
def test_invalid_or_missing_volatility_never_invents_ranges(v):
    for result in analyze_forecast(inputs(volatility=v)).values():
        assert result.expected_range["status"] == "UNAVAILABLE"
        assert all(s.return_range_pct is None for s in result.scenarios)


def test_scenario_weights_ranges_order_and_no_tail_coverage_claim():
    results = analyze_forecast(inputs())
    for result in results.values():
        bull, base, bear = result.scenarios
        p = result.probability_estimate
        assert (bull.heuristic_weight, base.heuristic_weight, bear.heuristic_weight) == (p.upside_probability, p.neutral_probability, p.downside_probability)
        assert -100 < bear.return_range_pct[0] < bear.return_range_pct[1] == base.return_range_pct[0]
        assert base.return_range_pct[1] == bull.return_range_pct[0] < bull.return_range_pct[1]
        assert result.expected_range["is_prediction_interval"] is False
    assert results["long_term"].scenarios[0].return_range_pct[1] > results["short_term"].scenarios[0].return_range_pct[1]


@pytest.mark.parametrize("sample_count,valid", [(20, (True, False, False)), (40, (True, True, False)), (126, (True, True, True))])
def test_range_history_requirements_are_horizon_specific(sample_count, valid):
    results = analyze_forecast(inputs(volatility=replace(inputs().volatility, sample_count=sample_count)))
    assert tuple(r.expected_range["status"] == "AVAILABLE" for r in results.values()) == valid


def test_extreme_volatility_fails_closed_without_overflow():
    value = inputs(volatility=replace(inputs().volatility, daily_log_volatility=5.))
    assert all(r.expected_range["status"] == "UNAVAILABLE" for r in analyze_forecast(value).values())


def test_future_risk_metadata_does_not_reduce_historical_or_live_confidence():
    base = inputs()
    future = inputs(risk_context={"veto": True, "observed_at": NOW,
        "available_at": NOW + timedelta(seconds=1), "historical_supported": True})
    assert scores(base) == scores(future)
    public = forecast_output(future, analyze_forecast(future))
    assert public["risk_context"]["status"] == "UNAVAILABLE"
    assert "EXECUTION_RISK_VETO_REMAINS_ACTIVE" not in public["dominant_risks"]
    verified = replace(future, risk_context={**future.risk_context, "available_at": NOW})
    assert analyze_forecast(verified)["short_term"].confidence < analyze_forecast(base)["short_term"].confidence


def test_future_reference_cannot_enter_public_output_or_future_label_contract():
    value = inputs(reference={"value": 900., "as_of": NOW, "source": "FUTURE_PRICE",
                              "available_at": NOW + timedelta(seconds=1)})
    result = forecast_output(value, analyze_forecast(value))
    assert result["reference_price"] == {}
    assert all(not result[h]["evaluation_contract"]["label_eligible"] for h in ("short_term", "medium_term", "long_term"))
