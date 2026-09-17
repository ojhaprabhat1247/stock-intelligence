from types import SimpleNamespace

from app.analysis.market_scan_runner import (
    _apply_fundamentals,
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

            analysis = SimpleNamespace(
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

        return SimpleNamespace(
            status="UNAVAILABLE",
            analysis=None,
            source=None,
            source_timestamp=None,
            error="not available",
        )


def test_apply_fundamentals_keeps_supported_qualified():

    scan_result = {
        "qualified": [
            {
                "symbol": "RELIANCE",
                "decision": "QUALIFIED",
            }
        ],

        "watchlist": [],
        "rejected": [],
        "blocked": [],
    }

    result = _apply_fundamentals(
        scan_result,
        FakeFundamentalService(
            "SUPPORTIVE"
        ),
    )

    assert (
        result["qualified_count"]
        == 1
    )

    assert (
        result["qualified"][0][
            "fundamental_support_state"
        ]
        == "SUPPORTIVE"
    )


def test_unavailable_fundamentals_moves_qualified_to_watch():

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

    result = _apply_fundamentals(
        scan_result,
        FakeFundamentalService(
            "UNAVAILABLE"
        ),
    )

    assert (
        result["qualified_count"]
        == 0
    )

    assert (
        result["watchlist_count"]
        == 1
    )


def test_rejected_setup_cannot_be_rescued():

    scan_result = {
        "qualified": [],
        "watchlist": [],

        "rejected": [
            {
                "symbol": "TEST",
                "decision": "REJECT",
            }
        ],

        "blocked": [],
    }

    result = _apply_fundamentals(
        scan_result,
        FakeFundamentalService(
            "SUPPORTIVE"
        ),
    )

    assert (
        result["rejected_count"]
        == 1
    )

    assert (
        result["qualified_count"]
        == 0
    )