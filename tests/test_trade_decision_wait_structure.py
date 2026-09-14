from app.analysis.trade_decision import (
    make_trade_decision,
)


def test_wait_for_structure_high_becomes_watchlist():

    opportunity = {
        "opportunity": "HIGH",
        "conflict": False,
    }

    trade_plan = {
        "status": "WAIT_FOR_STRUCTURE",
        "reason": "NO_VALID_SWING_LOW_BELOW_ENTRY",
        "entry_price": 1250.0,
    }

    result = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert result["decision"] == "WATCHLIST"
    assert result["reason"] == "WAIT_FOR_VALID_STRUCTURE"
    assert result["entry_price"] == 1250.0
    assert result["stop_price"] is None
    assert result["quantity"] == 0


def test_wait_for_structure_moderate_becomes_watchlist():

    opportunity = {
        "opportunity": "MODERATE",
        "conflict": False,
    }

    trade_plan = {
        "status": "WAIT_FOR_STRUCTURE",
        "reason": "NO_VALID_SWING_LOW_BELOW_ENTRY",
        "entry_price": 500.0,
    }

    result = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert result["decision"] == "WATCHLIST"
    assert result["reason"] == "WAIT_FOR_VALID_STRUCTURE"


def test_wait_for_structure_watchlist_stays_watchlist():

    opportunity = {
        "opportunity": "WATCHLIST",
        "conflict": False,
    }

    trade_plan = {
        "status": "WAIT_FOR_STRUCTURE",
        "reason": "NO_VALID_SWING_LOW_BELOW_ENTRY",
        "entry_price": 300.0,
    }

    result = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert result["decision"] == "WATCHLIST"


def test_wait_for_structure_low_is_rejected():

    opportunity = {
        "opportunity": "LOW",
        "conflict": False,
    }

    trade_plan = {
        "status": "WAIT_FOR_STRUCTURE",
        "reason": "NO_VALID_SWING_LOW_BELOW_ENTRY",
        "entry_price": 700.0,
    }

    result = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert result["decision"] == "REJECT"
    assert result["reason"] == "LOW_OPPORTUNITY"


def test_wait_for_structure_conflict_is_rejected():

    opportunity = {
        "opportunity": "HIGH",
        "conflict": True,
    }

    trade_plan = {
        "status": "WAIT_FOR_STRUCTURE",
        "reason": "NO_VALID_SWING_LOW_BELOW_ENTRY",
        "entry_price": 1000.0,
    }

    result = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert result["decision"] == "REJECT"
    assert result["reason"] == "OPPORTUNITY_CONFLICT"