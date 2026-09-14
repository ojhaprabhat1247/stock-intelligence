from app.analysis.trade_decision import (
    make_trade_decision,
)


def test_high_opportunity_and_valid_risk_is_qualified():
    opportunity = {
        "opportunity": "HIGH",
        "conflict": False,
    }

    trade_plan = {
        "status": "VALID",
        "reason": None,
        "entry_price": 500,
        "stop_price": 480,
        "target1": 540,
        "target2": 560,
        "quantity": 20,
        "actual_risk": 400,
    }

    result = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert result["decision"] == "QUALIFIED"
    assert result["reason"] == "SETUP_AND_RISK_VALID"


def test_moderate_opportunity_and_valid_risk_is_qualified():
    opportunity = {
        "opportunity": "MODERATE",
        "conflict": False,
    }

    trade_plan = {
        "status": "VALID",
        "reason": None,
    }

    result = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert result["decision"] == "QUALIFIED"


def test_watchlist_opportunity_stays_watchlist():
    opportunity = {
        "opportunity": "WATCHLIST",
        "conflict": False,
    }

    trade_plan = {
        "status": "VALID",
        "reason": None,
    }

    result = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert result["decision"] == "WATCHLIST"
    assert result["reason"] == "WAIT_FOR_BETTER_CONFIRMATION"


def test_risk_rejection_overrides_high_opportunity():
    opportunity = {
        "opportunity": "HIGH",
        "conflict": False,
    }

    trade_plan = {
        "status": "REJECT",
        "reason": "REJECT_TOO_WIDE",
    }

    result = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert result["decision"] == "REJECT"
    assert result["reason"] == "RISK_REJECTED"
    assert result["risk_reason"] == "REJECT_TOO_WIDE"


def test_conflict_rejects_trade():
    opportunity = {
        "opportunity": "HIGH",
        "conflict": True,
    }

    trade_plan = {
        "status": "VALID",
        "reason": None,
    }

    result = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert result["decision"] == "REJECT"
    assert result["reason"] == "OPPORTUNITY_CONFLICT"


def test_low_opportunity_is_rejected():
    opportunity = {
        "opportunity": "LOW",
        "conflict": False,
    }

    trade_plan = {
        "status": "VALID",
        "reason": None,
    }

    result = make_trade_decision(
        opportunity,
        trade_plan,
    )

    assert result["decision"] == "REJECT"
    assert result["reason"] == "LOW_OPPORTUNITY"