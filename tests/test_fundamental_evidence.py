from types import SimpleNamespace

from app.analysis.fundamental_evidence import (
    apply_fundamental_overlay,
    build_fundamental_evidence,
)


def _service_result(
    *,
    classification="GOOD",
    trajectory="IMPROVING",
    cash_quality="GOOD",
    turnaround=False,
    acceleration=False,
):

    analysis = SimpleNamespace(
        score=SimpleNamespace(
            total_score=76.0,
            classification=classification,
            confidence=90.0,
        ),

        trajectory=SimpleNamespace(
            overall=trajectory,
            revenue="IMPROVING",
            profit="IMPROVING",
            cashflow="IMPROVING",
            turnaround_detected=turnaround,
            acceleration_detected=acceleration,
        ),

        cashflow=SimpleNamespace(
            profit_quality=cash_quality,
        ),

        fundamental_view=classification,

        warnings=(),

        source="TEST",

        source_timestamp=None,
    )

    return SimpleNamespace(
        status="AVAILABLE",
        analysis=analysis,
        source="TEST",
        source_timestamp=None,
        error=None,
    )


def test_good_improving_fundamentals_support_setup():

    result = build_fundamental_evidence(
        _service_result()
    )

    assert (
        result["support_state"]
        == "SUPPORTIVE"
    )

    assert result["score"] == 76.0


def test_deteriorating_bad_cashflow_is_caution():

    result = build_fundamental_evidence(
        _service_result(
            classification="WEAK",
            trajectory="DETERIORATING",
            cash_quality="WEAK",
        )
    )

    assert (
        result["support_state"]
        == "CAUTION"
    )


def test_turnaround_is_not_auto_rejected():

    result = build_fundamental_evidence(
        _service_result(
            classification="WEAK",
            trajectory="TURNAROUND",
            cash_quality="WEAK",
            turnaround=True,
        )
    )

    assert (
        result["support_state"]
        == "SUPPORTIVE"
    )


def test_unavailable_fundamentals():

    result = build_fundamental_evidence(
        SimpleNamespace(
            status="UNAVAILABLE",
            analysis=None,
            source=None,
            source_timestamp=None,
            error="missing",
        )
    )

    assert (
        result["support_state"]
        == "UNAVAILABLE"
    )


def test_fundamentals_never_rescue_rejected_setup():

    record = {
        "symbol": "TEST",
        "decision": "REJECT",
        "reason": "LOW_OPPORTUNITY",
    }

    evidence = {
        "support_state": "SUPPORTIVE",
        "score": 90.0,
        "classification": "STRONG",
        "trajectory": "IMPROVING",
    }

    result = apply_fundamental_overlay(
        record,
        evidence,
    )

    assert (
        result["decision"]
        == "REJECT"
    )


def test_caution_downgrades_qualified_to_watchlist():

    record = {
        "symbol": "TEST",
        "decision": "QUALIFIED",
        "reason": "SETUP_AND_RISK_VALID",
    }

    evidence = {
        "support_state": "CAUTION",
        "score": 40.0,
        "classification": "WEAK",
        "trajectory": "DETERIORATING",
    }

    result = apply_fundamental_overlay(
        record,
        evidence,
    )

    assert (
        result["decision"]
        == "WATCHLIST"
    )

    assert (
        result["reason"]
        == "FUNDAMENTAL_CAUTION"
    )


def test_missing_fundamentals_downgrades_qualified():

    record = {
        "symbol": "TEST",
        "decision": "QUALIFIED",
    }

    evidence = {
        "support_state": "UNAVAILABLE",
        "score": None,
        "classification": "UNKNOWN",
        "trajectory": "UNKNOWN",
    }

    result = apply_fundamental_overlay(
        record,
        evidence,
    )

    assert (
        result["decision"]
        == "WATCHLIST"
    )