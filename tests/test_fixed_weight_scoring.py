from dataclasses import replace
import pytest
from app.analysis.decision_engine import (
    DecisionChannel, HORIZON_WEIGHTS, MAIN_HORIZON_WEIGHTS,
    _build_horizon_forecast, _main_intelligence_score, _final_decision,
)

FUNDS = {"FUNDAMENTAL_QUALITY", "FUNDAMENTAL_TRAJECTORY", "CASH_FLOW"}
NAMES = tuple(HORIZON_WEIGHTS["SHORT_TERM"])


def channels():
    result = {n: DecisionChannel(n, 100 if n == "CATALYST" else 40 if n in FUNDS else 60,
              "BULLISH" if n == "TECHNICAL" else "STABLE", 100, True) for n in NAMES}
    result["RISK"] = DecisionChannel("RISK", 100, "VALID", 100, True)
    return result


def missing(values, names):
    return {n: replace(ch, available=False, score=None, confidence=0, state="UNAVAILABLE")
            if n in names else ch for n, ch in values.items()}


def evaluate(values):
    forecasts = {h: _build_horizon_forecast(h, values) for h in HORIZON_WEIGHTS}
    score, confidence, _ = _main_intelligence_score(forecasts)
    decision = _final_decision(record={"decision": "QUALIFIED"}, channels=values,
        forecasts=forecasts, main_score=score, main_confidence=confidence, conflicts=())[0]
    return forecasts, score, confidence, decision


@pytest.mark.parametrize("horizon", HORIZON_WEIGHTS)
@pytest.mark.parametrize("target", NAMES)
@pytest.mark.parametrize("confidence", [50, 100])
def test_every_channel_coefficient_stays_absolute(horizon, target, confidence):
    base = channels()
    base[target] = replace(base[target], score=50, confidence=confidence)
    weight = HORIZON_WEIGHTS[horizon][target]
    # Includes single missing channels and the extreme of every other channel absent.
    for absent in [set(), set(NAMES)-{target}] + [{n} for n in NAMES if n != target]:
        low = missing(base, absent)
        high = {**low, target: replace(low[target], score=100)}
        a, b = _build_horizon_forecast(horizon, low), _build_horizon_forecast(horizon, high)
        if a.score is None:
            assert weight == 0 and b.score is None
            assert b.channel_audit[target]["directional_contribution"] == 0
            continue
        assert b.score - a.score == pytest.approx(50 * weight * confidence / 100, abs=.011)
        assert b.channel_audit[target]["raw_score_coefficient"] == weight * confidence / 100
        assert b.channel_audit[target]["configured_weight"] == weight


def test_all_available_score_and_coverage_are_expected():
    forecasts, main, confidence, state = evaluate(channels())
    assert [f.score for f in forecasts.values()] == [60.6, 56.8, 51.4]
    assert main == 57.43
    assert confidence == 100
    assert state == "WAIT_FOR_PULLBACK"


def test_weak_fundamentals_missing_no_longer_promotes_audit_case_to_buy():
    forecasts, main, confidence, state = evaluate(missing(channels(), FUNDS))
    assert [f.score for f in forecasts.values()] == [61.7, 60.0, 57.1]
    assert main == pytest.approx(57.67645, abs=1e-12)
    assert round(main, 2) == 57.68
    assert confidence == 72.45
    assert state == "WAIT_FOR_PULLBACK"
    for h, forecast in forecasts.items():
        expected = 100 * (1 - sum(HORIZON_WEIGHTS[h][n] for n in FUNDS))
        assert forecast.evidence_coverage == pytest.approx(expected)
        assert forecast.confidence == pytest.approx(expected)
        assert forecast.observed_evidence_confidence == 100
        audit = forecast.channel_audit["FUNDAMENTAL_QUALITY"]
        assert audit["state"] == "UNAVAILABLE" and audit["effective_score"] is None
        assert audit["directional_contribution"] == 0
    known = evaluate(channels())[0]
    assert all(known[h].score < forecasts[h].score for h in forecasts)


def test_only_catalyst_is_sparse_and_non_actionable():
    forecasts, main, confidence, state = evaluate(missing(channels(), set(NAMES)-{"CATALYST"}))
    for h, f in forecasts.items():
        assert f.score == 50 + 50 * HORIZON_WEIGHTS[h]["CATALYST"]
        assert f.evidence_coverage == pytest.approx(100 * HORIZON_WEIGHTS[h]["CATALYST"])
    expected = 50 + sum(MAIN_HORIZON_WEIGHTS[h] * HORIZON_WEIGHTS[h]["CATALYST"]
                        * (f.score - 50) for h, f in forecasts.items())
    assert main == pytest.approx(expected, abs=1e-12)
    assert main == pytest.approx(50.27125, abs=1e-12)
    assert round(main, 2) == 50.27
    assert state == "WATCH"


@pytest.mark.parametrize("horizon", MAIN_HORIZON_WEIGHTS)
@pytest.mark.parametrize("quality", [10, 50, 100])
def test_main_horizon_influence_cannot_borrow_weight(horizon, quality):
    template = _build_horizon_forecast(horizon, channels())
    for others_present in [False, True]:
        forecasts = {h: replace(template, horizon=h, score=50 if others_present else None,
                               confidence=100 if others_present else 0)
                     for h in MAIN_HORIZON_WEIGHTS}
        forecasts[horizon] = replace(template, score=50, confidence=quality)
        low = _main_intelligence_score(forecasts)[0]
        forecasts[horizon] = replace(template, score=100, confidence=quality)
        high = _main_intelligence_score(forecasts)[0]
        assert high - low == pytest.approx(50 * MAIN_HORIZON_WEIGHTS[horizon] * quality / 100, abs=.011)


@pytest.mark.parametrize("absent", [{"TECHNICAL"}, {"MARKET_RS"}, {"SECTOR_RS"}])
def test_missing_critical_evidence_is_discoverable_not_buy(absent):
    values = {n: replace(ch, score=95) for n, ch in channels().items()}
    assert evaluate(missing(values, absent))[3] in {"WATCH", "WAIT_FOR_BREAKOUT", "WAIT_FOR_PULLBACK"}


def test_strong_core_with_optional_channels_absent_still_evaluable():
    values = {n: replace(ch, score=95) for n, ch in channels().items()}
    assert evaluate(missing(values, {"CATALYST", "NEWS", "VALUATION"}))[3] == "BUY_READY"


def test_risk_veto_is_absolute_with_maximal_evidence():
    values = {n: replace(ch, score=100) for n, ch in channels().items()}
    values["RISK"] = replace(values["RISK"], veto=True)
    assert evaluate(values)[3] == "NO_VALID_SETUP"


def test_no_evidence_is_unavailable_not_verified_neutral():
    forecasts, main, confidence, _ = evaluate(missing(channels(), set(NAMES)))
    assert all(f.score is None for f in forecasts.values())
    assert main is None and confidence == 0
