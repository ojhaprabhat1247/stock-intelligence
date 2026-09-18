from datetime import datetime, timezone
from types import SimpleNamespace

import app.analysis.market_scan_runner as market_scan_runner

from app.analysis.market_scan_runner import (
    _apply_decision_engine,
    _apply_fundamentals,
)


SOURCE_TIME = datetime(
    2026,
    7,
    17,
    19,
    0,
    tzinfo=timezone.utc,
)


def _official_history():
    """
    Minimal normalized-style official NSE history.

    Five quarters are intentionally supplied so the
    financial catalyst adapter must use YoY rather than
    QoQ as its primary RESULTS comparison.
    """

    return SimpleNamespace(
        symbol="RELIANCE",
        source="NSE_OFFICIAL_FILINGS",
        source_timestamp=SOURCE_TIME,
        quarterly=(
            SimpleNamespace(
                period="Q1FY2026",
                revenue=250000.0,
                pat=18000.0,
                eps=12.0,
            ),
            SimpleNamespace(
                period="Q2FY2026",
                revenue=260000.0,
                pat=18500.0,
                eps=12.3,
            ),
            SimpleNamespace(
                period="Q3FY2026",
                revenue=270000.0,
                pat=19000.0,
                eps=12.6,
            ),
            SimpleNamespace(
                period="Q4FY2026",
                revenue=300000.0,
                pat=20500.0,
                eps=13.0,
            ),
            SimpleNamespace(
                period="Q1FY2027",
                revenue=310000.0,
                pat=22500.0,
                eps=15.0,
            ),
        ),
    )


def _supportive_analysis():
    return SimpleNamespace(
        score=SimpleNamespace(
            total_score=80.0,
            classification="GOOD",
            confidence=95.0,
        ),
        trajectory=SimpleNamespace(
            overall="IMPROVING",
            revenue="IMPROVING",
            profit="IMPROVING",
            cashflow="IMPROVING",
            turnaround_detected=False,
            acceleration_detected=True,
        ),
        cashflow=SimpleNamespace(
            profit_quality="GOOD",
        ),
        fundamental_view="GOOD",
        warnings=(),
        source="NSE_OFFICIAL_FILINGS",
        source_timestamp=SOURCE_TIME,
    )


class FakeFundamentalService:

    def __init__(
        self,
        state,
    ):
        self.state = state

    def get(
        self,
        symbol,
    ):
        if self.state == "SUPPORTIVE":

            return SimpleNamespace(
                status="AVAILABLE",
                analysis=_supportive_analysis(),
                history=_official_history(),
                source="NSE_OFFICIAL_FILINGS",
                source_timestamp=SOURCE_TIME,
                error=None,
            )

        return SimpleNamespace(
            status="UNAVAILABLE",
            analysis=None,
            history=None,
            source=None,
            source_timestamp=None,
            error="not available",
        )


def _scan_result(
    *,
    symbol="RELIANCE",
    decision="QUALIFIED",
):
    record = {
        "symbol": symbol,
        "decision": decision,
    }

    return {
        "qualified": (
            [record]
            if decision == "QUALIFIED"
            else []
        ),
        "watchlist": (
            [record]
            if decision == "WATCHLIST"
            else []
        ),
        "rejected": (
            [record]
            if decision == "REJECT"
            else []
        ),
        "blocked": [],
    }


def test_apply_fundamentals_keeps_supported_qualified():
    result = _apply_fundamentals(
        _scan_result(),
        FakeFundamentalService(
            "SUPPORTIVE"
        ),
    )

    assert result["qualified_count"] == 1

    record = result["qualified"][0]

    assert (
        record["fundamental_support_state"]
        == "SUPPORTIVE"
    )


def test_unavailable_fundamentals_moves_qualified_to_watch():
    result = _apply_fundamentals(
        _scan_result(),
        FakeFundamentalService(
            "UNAVAILABLE"
        ),
    )

    assert result["qualified_count"] == 0
    assert result["watchlist_count"] == 1


def test_rejected_setup_cannot_be_rescued():
    result = _apply_fundamentals(
        _scan_result(
            symbol="TEST",
            decision="REJECT",
        ),
        FakeFundamentalService(
            "SUPPORTIVE"
        ),
    )

    assert result["rejected_count"] == 1
    assert result["qualified_count"] == 0


def test_fundamental_stage_builds_verified_catalyst_evidence():
    """
    Regression coverage for:
    official NSE financial history
        -> financial catalyst adapter
        -> catalyst engine
        -> scan record catalyst_evidence.
    """

    result = _apply_fundamentals(
        _scan_result(),
        FakeFundamentalService(
            "SUPPORTIVE"
        ),
    )

    record = result["qualified"][0]

    assert "catalyst_evidence" in record
    assert "catalyst_analysis" in record

    evidence = record[
        "catalyst_evidence"
    ]

    analysis = record[
        "catalyst_analysis"
    ]

    assert evidence["available"] is True
    assert analysis["available"] is True

    assert evidence["score"] is not None
    assert evidence["confidence"] > 0.0

    assert (
        evidence["metadata"]["event_count"]
        == 1
    )

    event = (
        evidence["metadata"]["events"][0]
    )

    assert (
        event["event_type"]
        == "RESULTS"
    )

    assert (
        event["source"]
        == "NSE_OFFICIAL_FILINGS"
    )

    assert (
        event["metadata"][
            "verified_source"
        ]
        is True
    )


def test_financial_catalyst_uses_yoy_primary_comparison():
    result = _apply_fundamentals(
        _scan_result(),
        FakeFundamentalService(
            "SUPPORTIVE"
        ),
    )

    record = result["qualified"][0]

    event = (
        record["catalyst_evidence"]
        ["metadata"]
        ["events"][0]
    )

    metadata = event["metadata"]

    assert (
        metadata["comparison_method"]
        == "YOY"
    )

    assert (
        metadata["latest_period"]
        == "Q1FY2027"
    )

    assert (
        metadata["comparison_period"]
        == "Q1FY2026"
    )

    assert (
        metadata["qoq_comparison_period"]
        == "Q4FY2026"
    )


def test_unavailable_fundamentals_fail_closed_for_catalyst():
    result = _apply_fundamentals(
        _scan_result(),
        FakeFundamentalService(
            "UNAVAILABLE"
        ),
    )

    record = result["watchlist"][0]

    catalyst = record.get(
        "catalyst_evidence"
    )

    assert catalyst is not None
    assert catalyst["available"] is False
    assert catalyst["score"] is None


def test_decision_runner_passes_optional_evidence(
    monkeypatch,
):
    """
    Critical regression test.

    This catches the real bug where catalyst_analysis
    existed on the scan record but _apply_decision_engine
    called apply_decision_engine(record) without passing
    catalyst_evidence.
    """

    captured = []

    def fake_apply_decision_engine(
        record,
        *,
        catalyst_evidence=None,
        valuation_evidence=None,
        news_evidence=None,
    ):
        captured.append(
            {
                "record": record,
                "catalyst_evidence": (
                    catalyst_evidence
                ),
                "valuation_evidence": (
                    valuation_evidence
                ),
                "news_evidence": (
                    news_evidence
                ),
            }
        )

        return {
            **record,
            "decision_engine_tested": True,
        }

    monkeypatch.setattr(
        market_scan_runner,
        "apply_decision_engine",
        fake_apply_decision_engine,
    )

    catalyst_evidence = {
        "available": True,
        "score": 65.0,
        "state": "POSITIVE",
        "confidence": 60.0,
    }

    news_evidence = {
        "available": True,
        "score": 55.0,
    }

    valuation_evidence = {
        "available": True,
        "score": 52.0,
    }

    scan_result = {
        "qualified": [
            {
                "symbol": "RELIANCE",
                "decision": "QUALIFIED",
                "catalyst_evidence": (
                    catalyst_evidence
                ),
                "news_evidence": (
                    news_evidence
                ),
                "valuation_evidence": (
                    valuation_evidence
                ),
            }
        ],
        "watchlist": [],
        "rejected": [],
        "blocked": [],
    }

    result = _apply_decision_engine(
        scan_result
    )

    assert len(captured) == 1

    call = captured[0]

    assert (
        call["catalyst_evidence"]
        is catalyst_evidence
    )

    assert (
        call["news_evidence"]
        is news_evidence
    )

    assert (
        call["valuation_evidence"]
        is valuation_evidence
    )

    assert (
        result["qualified"][0]
        ["decision_engine_tested"]
        is True
    )


def test_decision_runner_handles_missing_optional_evidence(
    monkeypatch,
):
    """
    Optional channels must fail closed instead of
    crashing or fabricating neutral evidence.
    """

    captured = []

    def fake_apply_decision_engine(
        record,
        *,
        catalyst_evidence=None,
        valuation_evidence=None,
        news_evidence=None,
    ):
        captured.append(
            (
                catalyst_evidence,
                news_evidence,
                valuation_evidence,
            )
        )

        return dict(record)

    monkeypatch.setattr(
        market_scan_runner,
        "apply_decision_engine",
        fake_apply_decision_engine,
    )

    scan_result = {
        "qualified": [
            {
                "symbol": "TEST",
                "decision": "QUALIFIED",
            }
        ],
        "watchlist": [],
        "rejected": [],
        "blocked": [],
    }

    _apply_decision_engine(
        scan_result
    )

    assert captured == [
        (
            None,
            None,
            None,
        )
    ]


def test_unified_runner_calls_catalyst_engine_once_and_preserves_fundamentals(monkeypatch):
    import app.analysis.unified_catalyst as unified
    from app.catalysts.schemas import RawAnnouncement
    calls = []
    original = unified.analyze_catalysts
    def score(events, **kwargs):
        calls.append(tuple(events))
        return original(events, **kwargs)
    monkeypatch.setattr(unified, "analyze_catalysts", score)
    class Announcements:
        def get(self, symbol):
            return [RawAnnouncement(symbol, "NSE", "Bagging/Receiving of orders/contracts",
                                    SOURCE_TIME, description="Received orders worth Rs 900 crore.")]
    service = FakeFundamentalService("SUPPORTIVE")
    result = _apply_fundamentals(_scan_result(), service,
        catalyst_service=unified.UnifiedCatalystService(Announcements()))
    record = result["qualified"][0]
    assert len(calls) == 1
    assert {e.metadata["source_channel"] for e in calls[0]} == {"RESULTS", "NSE_ANNOUNCEMENT"}
    assert record["catalyst_evidence"]["metadata"]["event_count"] == 2
    # Reusing results history does not rewrite the fundamental service's analysis.
    assert service.get("RELIANCE").analysis.score.total_score == 80.0


def test_failed_fundamental_provider_does_not_abort_announcement_path():
    from app.analysis.unified_catalyst import UnifiedCatalystService
    from app.catalysts.schemas import RawAnnouncement
    class Failed:
        def get(self, symbol):
            raise RuntimeError("unavailable")
    class Announcements:
        def get(self, symbol):
            return [RawAnnouncement(symbol, "NSE", "Bagging/Receiving of orders/contracts", SOURCE_TIME)]
    result = _apply_fundamentals(_scan_result(), Failed(),
        catalyst_service=UnifiedCatalystService(Announcements()))
    records = result["qualified"] + result["watchlist"] + result["rejected"]
    assert records[0]["catalyst_evidence"]["available"] is True
