from app.analysis.decision_engine import (
    AVOID,
    BLOCK,
    BUY_READY,
    LONG_TERM,
    MEDIUM_TERM,
    NO_VALID_SETUP,
    SHORT_TERM,
    WATCH,
    WAIT_FOR_BREAKOUT,
    apply_decision_engine,
    build_decision_engine_result,
)


def _base_record() -> dict:
    return {
        "symbol": "TEST",

        "decision": "QUALIFIED",
        "reason": "SETUP_AND_RISK_VALID",

        "technical_bias": "BULLISH",
        "technical_quality": "STRONG",

        "technical": {
            "bias": "BULLISH",
            "quality": "STRONG",
            "trend": "STRONG_BULLISH",
            "rsi": 62.0,
            "macd_direction": "BULLISH",
        },

        "market_rs": {
            "periods": {
                "1M": {
                    "relative_return": 8.0,
                    "state": "OUTPERFORMING",
                },
                "3M": {
                    "relative_return": 12.0,
                    "state": "OUTPERFORMING",
                },
                "6M": {
                    "relative_return": 18.0,
                    "state": "OUTPERFORMING",
                },
            },
            "acceleration": "IMPROVING",
        },

        "sector_rs": {
            "periods": {
                "1M": {
                    "relative_return": 4.0,
                    "state": "OUTPERFORMING",
                },
                "3M": {
                    "relative_return": 6.0,
                    "state": "OUTPERFORMING",
                },
                "6M": {
                    "relative_return": 8.0,
                    "state": "OUTPERFORMING",
                },
            },
            "acceleration": "IMPROVING",
        },

        "leader": {
            "score": 85.0,
            "classification": "STRONG_LEADER",
            "acceleration": "ACCELERATING",
        },

        "leader_score": 85.0,
        "leader_classification": "STRONG_LEADER",

        "trade_plan": {
            "status": "VALID",
            "reason": None,
            "entry_price": 100.0,
            "stop_price": 95.0,
            "target1": 112.0,
            "target2": 120.0,
            "rr1": 2.4,
            "stop_percent": 5.0,
        },

        "entry_price": 100.0,
        "stop_price": 95.0,
        "target1": 112.0,
        "target2": 120.0,
        "quantity": 20,
        "actual_risk": 100.0,

        "fundamental": {
            "status": "AVAILABLE",
            "support_state": "SUPPORTIVE",
            "score": 82.0,
            "classification": "STRONG",
            "confidence": 100.0,
            "trajectory": "IMPROVING",
            "revenue_trend": "RAPIDLY_IMPROVING",
            "profit_trend": "IMPROVING",
            "cashflow_trend": "IMPROVING",
            "cashflow_quality": "STRONG",
            "turnaround": False,
            "acceleration": True,
            "warnings": (),
            "source": "TEST",
            "source_timestamp": None,
        },
    }


def test_strong_multichannel_setup_is_buy_ready():
    result = build_decision_engine_result(
        _base_record()
    )

    assert result["decision_state"] == BUY_READY
    assert result["decision_score"] is not None
    assert result["decision_score"] >= 60.0

    assert (
        result["main_prediction"]["decision"]
        == BUY_READY
    )


def test_independent_predictions_are_exposed():
    result = build_decision_engine_result(
        _base_record()
    )

    predictions = result[
        "independent_predictions"
    ]

    assert "technical" in predictions
    assert "market_relative_strength" in predictions
    assert "sector_relative_strength" in predictions
    assert "leadership" in predictions
    assert "fundamental" in predictions
    assert "cash_flow" in predictions
    assert "catalyst" in predictions
    assert "news" in predictions
    assert "valuation" in predictions

    assert (
        predictions["technical"]["available"]
        is True
    )

    assert (
        predictions["fundamental"]["available"]
        is True
    )

    assert (
        predictions["cash_flow"]["available"]
        is True
    )


def test_all_three_horizon_forecasts_exist():
    result = build_decision_engine_result(
        _base_record()
    )

    forecasts = result["forecasts"]

    assert SHORT_TERM in forecasts
    assert MEDIUM_TERM in forecasts
    assert LONG_TERM in forecasts

    assert (
        forecasts[SHORT_TERM]["horizon"]
        == SHORT_TERM
    )

    assert (
        forecasts[MEDIUM_TERM]["horizon"]
        == MEDIUM_TERM
    )

    assert (
        forecasts[LONG_TERM]["horizon"]
        == LONG_TERM
    )


def test_short_term_forecast_has_scenario_probabilities():
    result = build_decision_engine_result(
        _base_record()
    )

    forecast = result[
        "forecasts"
    ][SHORT_TERM]

    assert (
        forecast["bull_probability"]
        is not None
    )

    assert (
        forecast["base_probability"]
        is not None
    )

    assert (
        forecast["bear_probability"]
        is not None
    )

    total = (
        forecast["bull_probability"]
        + forecast["base_probability"]
        + forecast["bear_probability"]
    )

    assert abs(total - 100.0) < 0.1


def test_invalid_risk_structure_has_absolute_veto():
    record = _base_record()

    record["trade_plan"] = {
        "status": "WAIT_FOR_STRUCTURE",
        "reason": (
            "NO_VALID_SWING_LOW_BELOW_ENTRY"
        ),
        "entry_price": 100.0,
        "stop_price": None,
        "target1": None,
        "target2": None,
        "rr1": None,
        "stop_percent": None,
    }

    result = build_decision_engine_result(
        record
    )

    assert (
        result["decision_state"]
        == NO_VALID_SETUP
    )

    assert "RISK" in result["vetoes"]

    assert (
        result["main_prediction"]
        ["risk_gate"]["veto"]
        is True
    )


def test_good_fundamentals_cannot_rescue_bearish_setup():
    record = _base_record()

    record["decision"] = "REJECT"

    record["technical"]["bias"] = "BEARISH"
    record["technical_bias"] = "BEARISH"

    result = build_decision_engine_result(
        record
    )

    assert result["decision_state"] == AVOID

    assert (
        result["independent_predictions"]
        ["fundamental"]["score"]
        is not None
    )


def test_missing_optional_evidence_does_not_become_neutral_score():
    result = build_decision_engine_result(
        _base_record()
    )

    channels = result["channels"]

    assert (
        channels["CATALYST"]["available"]
        is False
    )

    assert (
        channels["CATALYST"]["score"]
        is None
    )

    assert (
        channels["NEWS"]["available"]
        is False
    )

    assert (
        channels["NEWS"]["score"]
        is None
    )

    assert (
        channels["VALUATION"]["available"]
        is False
    )

    assert (
        channels["VALUATION"]["score"]
        is None
    )


def test_verified_catalyst_is_separate_prediction():
    result = build_decision_engine_result(
        _base_record(),
        catalyst_evidence={
            "available": True,
            "score": 90.0,
            "state": "STRONG_POSITIVE",
            "confidence": 100.0,
            "reasons": (
                "Confirmed material order",
            ),
            "metadata": {
                "source": "NSE_OFFICIAL",
            },
        },
    )

    catalyst = result[
        "independent_predictions"
    ]["catalyst"]

    assert catalyst["available"] is True
    assert catalyst["score"] == 90.0

    assert (
        catalyst["outlook"]
        == "STRONG_POSITIVE"
    )


def test_news_and_catalyst_are_separate_channels():
    result = build_decision_engine_result(
        _base_record(),
        catalyst_evidence={
            "available": True,
            "score": 90.0,
            "state": "POSITIVE",
            "confidence": 100.0,
        },
        news_evidence={
            "available": True,
            "score": 40.0,
            "state": "NEUTRAL",
            "confidence": 80.0,
        },
    )

    channels = result["channels"]

    assert (
        channels["CATALYST"]["score"]
        == 90.0
    )

    assert (
        channels["NEWS"]["score"]
        == 40.0
    )


def test_low_confidence_evidence_has_reduced_effect():
    record = _base_record()

    high_confidence = (
        build_decision_engine_result(
            record,
            catalyst_evidence={
                "available": True,
                "score": 100.0,
                "state": "STRONG_POSITIVE",
                "confidence": 100.0,
            },
        )
    )

    low_confidence = (
        build_decision_engine_result(
            record,
            catalyst_evidence={
                "available": True,
                "score": 100.0,
                "state": "STRONG_POSITIVE",
                "confidence": 10.0,
            },
        )
    )

    high_short = (
        high_confidence["forecasts"]
        [SHORT_TERM]["score"]
    )

    low_short = (
        low_confidence["forecasts"]
        [SHORT_TERM]["score"]
    )

    assert high_short > low_short


def test_fundamental_prediction_is_independent_from_technical():
    record = _base_record()

    record["technical"]["bias"] = "BEARISH"
    record["technical_bias"] = "BEARISH"
    record["decision"] = "REJECT"

    result = build_decision_engine_result(
        record
    )

    fundamental = result[
        "independent_predictions"
    ]["fundamental"]

    technical = result[
        "independent_predictions"
    ]["technical"]

    assert fundamental["score"] >= 70.0

    assert technical["outlook"] in {
        "BEARISH",
        "STRONGLY_BEARISH",
    }

    assert (
        result["decision_state"]
        == AVOID
    )


def test_cashflow_prediction_is_independent():
    result = build_decision_engine_result(
        _base_record()
    )

    cashflow = result[
        "independent_predictions"
    ]["cash_flow"]

    assert cashflow["available"] is True
    assert cashflow["score"] is not None

    assert cashflow["outlook"] in {
        "STRONG_AND_IMPROVING",
        "HEALTHY",
    }


def test_weak_market_rs_prevents_buy_ready():
    record = _base_record()

    record["market_rs"] = {
        "periods": {
            "1M": {
                "relative_return": -15.0,
                "state": "UNDERPERFORMING",
            },
            "3M": {
                "relative_return": -12.0,
                "state": "UNDERPERFORMING",
            },
            "6M": {
                "relative_return": -10.0,
                "state": "UNDERPERFORMING",
            },
        },
        "acceleration": "DETERIORATING",
    }

    result = build_decision_engine_result(
        record
    )

    assert (
        result["decision_state"]
        != BUY_READY
    )

    assert result["decision_state"] in {
        WAIT_FOR_BREAKOUT,
        WATCH,
        AVOID,
    }


def test_upstream_block_becomes_block():
    record = _base_record()

    record["blocked"] = True

    result = build_decision_engine_result(
        record
    )

    assert (
        result["decision_state"]
        == BLOCK
    )


def test_stale_data_becomes_block():
    record = _base_record()

    record["freshness_status"] = "STALE"

    result = build_decision_engine_result(
        record
    )

    assert (
        result["decision_state"]
        == BLOCK
    )


def test_apply_decision_engine_preserves_legacy_decision():
    record = _base_record()

    result = apply_decision_engine(
        record
    )

    assert (
        result["decision"]
        == "QUALIFIED"
    )

    assert (
        result["reason"]
        == "SETUP_AND_RISK_VALID"
    )

    assert "decision_engine" in result
    assert "main_prediction" in result

    assert (
        "independent_predictions"
        in result
    )

    assert "forecasts" in result


def test_main_prediction_contains_all_horizons():
    result = build_decision_engine_result(
        _base_record()
    )

    main = result[
        "main_prediction"
    ]

    assert "short_term" in main
    assert "medium_term" in main
    assert "long_term" in main

    assert (
        "scenario_probabilities"
        in main
    )


def test_decision_engine_is_versioned():
    result = build_decision_engine_result(
        _base_record()
    )

    assert (
        result["model_version"]
        == "decision-v2.0"
    )

    assert (
        result["policy_version"]
        == "policy-v2.1-fixed-weights"
    )


def test_unified_strong_catalyst_cannot_bypass_risk_veto():
    record = _base_record()
    record["trade_plan"] = {"status": "WAIT_FOR_STRUCTURE", "reason": "NO_VALID_STOP"}
    from app.analysis.unified_catalyst import aggregate_catalysts, SourceBatch
    from app.analysis.catalyst_engine import CatalystEvent
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    evidence = aggregate_catalysts((SourceBatch("RESULTS", (
        CatalystEvent("r", "RESULTS", "POSITIVE", 100, 100, now),)),), as_of=now)
    result = build_decision_engine_result(record, catalyst_evidence=evidence.as_decision_evidence())
    assert result["decision_state"] == NO_VALID_SETUP
    assert "RISK" in result["vetoes"]
