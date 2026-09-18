"""Action gates consume numerical evidence, never its display rounding."""
from dataclasses import replace
import pytest
from app.analysis.decision_engine import (
    DecisionChannel, HORIZON_WEIGHTS,
    _build_horizon_forecast, _main_intelligence_score, _final_decision,
)


def evidence(score=80, confidence=100):
    channels = {n: DecisionChannel(n, score, 'BULLISH' if n == 'TECHNICAL' else 'STABLE',
                                  confidence, True) for n in HORIZON_WEIGHTS['SHORT_TERM']}
    channels['RISK'] = DecisionChannel('RISK', 100, 'VALID', 100, True)
    forecasts = {h: _build_horizon_forecast(h, channels) for h in HORIZON_WEIGHTS}
    return channels, forecasts


def decide(channels, forecasts, main=80, confidence=100):
    return _final_decision(record={'decision': 'QUALIFIED'}, channels=channels,
        forecasts=forecasts, main_score=main, main_confidence=confidence, conflicts=())[0]


@pytest.mark.parametrize('score,expected', [(61.996, 'WAIT_FOR_PULLBACK'),
                                           (62.0, 'BUY_READY'), (62.004, 'BUY_READY')])
def test_full_flow_short_boundary_and_display(score, expected):
    channels, forecasts = evidence(score)
    main, confidence, _ = _main_intelligence_score(forecasts)
    assert forecasts['SHORT_TERM'].score == pytest.approx(score, abs=1e-12)
    assert main == pytest.approx(score, abs=1e-12)
    assert forecasts['SHORT_TERM'].as_dict()['score'] == 62.0
    assert decide(channels, forecasts, main, confidence) == expected


@pytest.mark.parametrize('offset', [-.004, 0, .004])
@pytest.mark.parametrize('field,threshold,below,confirmed', [
    ('short', 62, 'WAIT_FOR_PULLBACK', 'BUY_READY'),
    ('main', 60, 'WAIT_FOR_PULLBACK', 'BUY_READY'),
    ('medium', 50, 'WAIT_FOR_PULLBACK', 'BUY_READY'),
    ('confidence', 50, 'WAIT_FOR_PULLBACK', 'BUY_READY'),
    ('coverage', 55, 'WAIT_FOR_PULLBACK', 'BUY_READY'),
    ('market', 55, 'WAIT_FOR_BREAKOUT', 'BUY_READY'),
    ('sector', 50, 'WAIT_FOR_BREAKOUT', 'BUY_READY'),
    ('short_wait', 55, 'WATCH', 'WAIT_FOR_BREAKOUT'),
    ('main_wait', 55, 'WATCH', 'WAIT_FOR_PULLBACK'),
    ('main_watch', 45, 'AVOID', 'WATCH'),
    ('quality_caution', 35, 'AVOID', 'BUY_READY'),
    ('cashflow_caution', 30, 'AVOID', 'BUY_READY'),
])
def test_action_thresholds_below_at_above(field, threshold, below, confirmed, offset):
    channels, forecasts = evidence()
    value = threshold + offset
    main, confidence = 80, 100
    if field in {'short', 'medium'}:
        h = 'SHORT_TERM' if field == 'short' else 'MEDIUM_TERM'
        forecasts[h] = replace(forecasts[h], score=value)
    elif field in {'main', 'main_wait', 'main_watch'}:
        main = value
    elif field == 'confidence':
        confidence = value
    elif field == 'coverage':
        forecasts['SHORT_TERM'] = replace(forecasts['SHORT_TERM'], evidence_coverage=value)
    elif field in {'market', 'sector'}:
        name = 'MARKET_RS' if field == 'market' else 'SECTOR_RS'
        channels[name] = replace(channels[name], score=value)
    elif field == 'short_wait':
        channels['MARKET_RS'] = replace(channels['MARKET_RS'], available=False, score=None)
        forecasts['SHORT_TERM'] = replace(forecasts['SHORT_TERM'], score=value)
        main = 50
    else:
        channels['FUNDAMENTAL_TRAJECTORY'] = replace(channels['FUNDAMENTAL_TRAJECTORY'], state='DETERIORATING')
        name = 'FUNDAMENTAL_QUALITY' if field == 'quality_caution' else 'CASH_FLOW'
        channels[name] = replace(channels[name], score=value)
    assert decide(channels, forecasts, main, confidence) == (below if offset < 0 else confirmed)


@pytest.mark.parametrize('value', [49.996, 50, 50.004])
def test_confidence_precision_survives_horizon_and_main(value):
    _, forecasts = evidence(confidence=value)
    for forecast in forecasts.values():
        assert forecast.confidence == pytest.approx(value, abs=1e-12)
        assert forecast.as_dict()['confidence'] == 50
    _, confidence, _ = _main_intelligence_score(forecasts)
    assert confidence == pytest.approx(value, abs=1e-12)
    assert (confidence >= 50) == (value >= 50)


@pytest.mark.parametrize('value', [59.996, 60, 60.004, 54.996, 55, 55.004, 44.996, 45, 45.004])
def test_main_precision_survives_aggregation(value):
    _, forecasts = evidence(value)
    main, _, _ = _main_intelligence_score(forecasts)
    assert main == pytest.approx(value, abs=1e-12)
    assert (main >= round(value)) == (value >= round(value))


def test_coverage_is_not_rounded_in_forecast(monkeypatch):
    # Production weights have coarse increments; exercise the accumulator without
    # changing deployed weights or inventing a new production action threshold.
    monkeypatch.setitem(HORIZON_WEIGHTS, 'SHORT_TERM', {'TECHNICAL': .54996, 'NEWS': .45004})
    channels = {'TECHNICAL': DecisionChannel('TECHNICAL', 80, 'BULLISH', 100, True)}
    forecast = _build_horizon_forecast('SHORT_TERM', channels)
    assert forecast.evidence_coverage == pytest.approx(54.996, abs=1e-12)
    assert forecast.evidence_coverage < 55
    assert forecast.as_dict()['evidence_coverage'] == 55


@pytest.mark.parametrize('score,expected', [(61.996, 'WAIT_FOR_PULLBACK'), (62, 'BUY_READY')])
def test_public_result_keeps_rounded_display_and_unrounded_audit(monkeypatch, score, expected):
    import app.analysis.decision_engine as engine
    channels, _ = evidence(score)
    for function, name in [('_technical_channel', 'TECHNICAL'),
                           ('_leadership_channel', 'LEADERSHIP'), ('_risk_channel', 'RISK')]:
        monkeypatch.setattr(engine, function, lambda record, name=name: channels[name])
    monkeypatch.setattr(engine, '_relative_strength_channel', lambda name, payload: channels[name])
    monkeypatch.setattr(engine, '_optional_channel', lambda name, payload: channels[name])
    monkeypatch.setattr(engine, '_fundamental_channels', lambda record: tuple(
        channels[name] for name in ('FUNDAMENTAL_QUALITY', 'FUNDAMENTAL_TRAJECTORY', 'CASH_FLOW')))
    result = engine.build_decision_engine_result({'decision': 'QUALIFIED'})
    assert result['decision_state'] == expected
    assert result['decision_score'] == result['main_prediction']['score'] == 62
    assert result['forecasts']['SHORT_TERM']['score'] == 62
    assert result['main_prediction']['horizon_audit']['SHORT_TERM']['score'] == pytest.approx(score, abs=1e-12)
