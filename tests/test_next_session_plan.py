import pytest

from app.analysis.next_session_plan import (
    build_next_session_plan,
    build_next_session_plans,
)


def make_record(
    *,
    symbol="RELIANCE.NS",
    market_session="CLOSED",
    decision="BUY",
    trade_plan_status="VALID",
    stop_price=1200.0,
    target1=1350.0,
):
    return {
        "symbol": symbol,
        "market_session": market_session,
        "decision": decision,
        "opportunity_state": "STRONG",
        "technical_bias": "BULLISH",
        "technical_quality": "STRONG",
        "ranking_classification": "HIGH",
        "ranking_score": 82.5,
        "leader_score": 78.0,
        "reference_price": 1250.0,
        "rr1": 2.0,

        "trade_plan": {
            "status": trade_plan_status,
            "entry_price": 1250.0,
            "stop_price": stop_price,
            "target1": target1,
            "target2": 1450.0,
            "quantity": 10,
        },

        "data_sources": {
            "stock": "ANGEL_ONE",
            "market": "ANGEL_ONE",
            "sector": "ANGEL_ONE",
        },

        "data_timestamps": {
            "stock": "2026-09-15",
            "market": "2026-09-15",
            "sector": "2026-09-15",
        },
    }


def test_closed_qualified_setup_requires_revalidation():
    plan = build_next_session_plan(
        make_record()
    )

    assert (
        plan["plan_state"]
        == "READY_FOR_REVALIDATION"
    )

    assert (
        plan["requires_live_revalidation"]
        is True
    )

    assert plan["live_decision"] is None

    assert (
        plan["planned_entry_price"]
        == 1250.0
    )

    assert (
        plan["planned_stop_price"]
        == 1200.0
    )

    assert (
        plan["planned_target1"]
        == 1350.0
    )


def test_closed_watch_setup_is_watch_next_session():
    plan = build_next_session_plan(
        make_record(
            decision="WATCH",
        )
    )

    assert (
        plan["plan_state"]
        == "WATCH_NEXT_SESSION"
    )

    assert (
        plan["requires_live_revalidation"]
        is True
    )


def test_rejected_setup_is_avoid_next_session():
    plan = build_next_session_plan(
        make_record(
            decision="REJECTED",
        )
    )

    assert (
        plan["plan_state"]
        == "AVOID_NEXT_SESSION"
    )


def test_missing_valid_stop_blocks_trade_setup():
    plan = build_next_session_plan(
        make_record(
            stop_price=None,
        )
    )

    assert (
        plan["plan_state"]
        == "NO_VALID_SETUP"
    )


def test_missing_target_blocks_trade_setup():
    plan = build_next_session_plan(
        make_record(
            target1=None,
        )
    )

    assert (
        plan["plan_state"]
        == "NO_VALID_SETUP"
    )


def test_wait_for_structure_has_no_valid_setup():
    plan = build_next_session_plan(
        make_record(
            trade_plan_status=(
                "WAIT_FOR_STRUCTURE"
            ),
        )
    )

    assert (
        plan["plan_state"]
        == "NO_VALID_SETUP"
    )


@pytest.mark.parametrize(
    "session",
    [
        "OPEN",
        "SPECIAL_OPEN",
    ],
)
def test_open_market_record_cannot_become_next_session_plan(
    session,
):
    plan = build_next_session_plan(
        make_record(
            market_session=session,
        )
    )

    assert (
        plan["plan_state"]
        == "NOT_APPLICABLE"
    )

    assert (
        plan["requires_live_revalidation"]
        is True
    )


def test_invalid_record_type_is_rejected():
    with pytest.raises(
        ValueError,
        match="dictionary",
    ):
        build_next_session_plan(
            "invalid"
        )


def test_missing_symbol_is_rejected():
    record = make_record(
        symbol="",
    )

    with pytest.raises(
        ValueError,
        match="symbol",
    ):
        build_next_session_plan(
            record
        )


def test_missing_market_session_is_rejected():
    record = make_record(
        market_session="",
    )

    with pytest.raises(
        ValueError,
        match="Market session",
    ):
        build_next_session_plan(
            record
        )


def test_plan_preserves_audit_metadata():
    record = make_record()

    plan = build_next_session_plan(
        record
    )

    assert (
        plan["data_sources"]
        == record["data_sources"]
    )

    assert (
        plan["data_timestamps"]
        == record["data_timestamps"]
    )


def test_batch_separates_plan_states():
    records = [
        make_record(
            symbol="READY.NS",
            decision="BUY",
        ),

        make_record(
            symbol="WATCH.NS",
            decision="WATCH",
        ),

        make_record(
            symbol="AVOID.NS",
            decision="REJECTED",
        ),

        make_record(
            symbol="NOSTRUCT.NS",
            trade_plan_status=(
                "WAIT_FOR_STRUCTURE"
            ),
        ),
    ]

    result = build_next_session_plans(
        records
    )

    assert result["total_count"] == 4

    assert result["ready_count"] == 1
    assert result["watch_count"] == 1
    assert result["avoid_count"] == 1
    assert result["no_setup_count"] == 1
    assert result["blocked_count"] == 0


def test_batch_bad_record_does_not_destroy_other_plans():
    records = [
        make_record(
            symbol="GOOD.NS",
        ),
        {
            "symbol": "",
            "market_session": "CLOSED",
        },
    ]

    result = build_next_session_plans(
        records
    )

    assert result["total_count"] == 2
    assert result["ready_count"] == 1
    assert result["blocked_count"] == 1

    assert (
        result["blocked"][0]["reason"]
        == "NEXT_SESSION_PLAN_ERROR"
    )


def test_batch_open_market_record_is_blocked():
    result = build_next_session_plans(
        [
            make_record(
                market_session="OPEN",
            )
        ]
    )

    assert result["ready_count"] == 0
    assert result["blocked_count"] == 1

    assert (
        result["blocked"][0][
            "plan_state"
        ]
        == "NOT_APPLICABLE"
    )


def test_quantity_is_preserved_as_integer():
    plan = build_next_session_plan(
        make_record()
    )

    assert (
        plan["planned_quantity"]
        == 10
    )

    assert isinstance(
        plan["planned_quantity"],
        int,
    )