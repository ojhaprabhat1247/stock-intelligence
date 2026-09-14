from app.analysis.trade_decision import (
    make_trade_decision,
)

from app.analysis.ranking_score import (
    calculate_ranking_score,
)

from app.analysis.scanner import (
    rank_scan_results,
)


def build_scanner_record(
    symbol,
    technical,
    opportunity,
    trade_plan,
):
    decision = make_trade_decision(
        opportunity,
        trade_plan,
    )

    ranking = calculate_ranking_score(
        technical,
        opportunity,
        trade_plan,
    )

    return {
        **decision,
        "symbol": symbol,
        "ranking_score": ranking["score"],
        "ranking_classification": ranking[
            "classification"
        ],
        "leader_score": opportunity.get(
            "leader_score",
            0,
        ),
        "rr1": trade_plan.get(
            "rr1",
            0,
        ),
    }


def test_real_ranking_engine_controls_scanner_order():

    technical_a = {
        "quality": "STRONG",
        "bias": "BULLISH",
    }

    opportunity_a = {
        "opportunity": "HIGH",
        "conflict": False,
        "leader_score": 90,
    }

    trade_a = {
        "status": "VALID",
        "reason": None,
        "rr1": 3.0,
        "stop_percent": 2.5,
        "entry_price": 500,
        "stop_price": 485,
        "target1": 545,
        "target2": 560,
        "quantity": 30,
        "actual_risk": 450,
    }

    technical_b = {
        "quality": "MODERATE",
        "bias": "BULLISH",
    }

    opportunity_b = {
        "opportunity": "MODERATE",
        "conflict": False,
        "leader_score": 80,
    }

    trade_b = {
        "status": "VALID",
        "reason": None,
        "rr1": 2.0,
        "stop_percent": 4.0,
        "entry_price": 300,
        "stop_price": 288,
        "target1": 324,
        "target2": 336,
        "quantity": 40,
        "actual_risk": 480,
    }

    stock_a = build_scanner_record(
        "AAA",
        technical_a,
        opportunity_a,
        trade_a,
    )

    stock_b = build_scanner_record(
        "BBB",
        technical_b,
        opportunity_b,
        trade_b,
    )

    result = rank_scan_results(
        [
            stock_b,
            stock_a,
        ]
    )

    assert result["qualified_count"] == 2

    assert (
        result["qualified"][0]["symbol"]
        == "AAA"
    )

    assert (
        result["qualified"][1]["symbol"]
        == "BBB"
    )

    assert (
        result["qualified"][0][
            "ranking_score"
        ]
        >
        result["qualified"][1][
            "ranking_score"
        ]
    )


def test_risk_veto_survives_entire_ranking_pipeline():

    technical = {
        "quality": "STRONG",
        "bias": "BULLISH",
    }

    opportunity = {
        "opportunity": "HIGH",
        "conflict": False,
        "leader_score": 100,
    }

    trade_plan = {
        "status": "REJECT",
        "reason": "REJECT_TOO_WIDE",
        "rr1": 5.0,
        "stop_percent": 12.0,
    }

    stock = build_scanner_record(
        "RISKY",
        technical,
        opportunity,
        trade_plan,
    )

    result = rank_scan_results(
        [stock]
    )

    assert stock["decision"] == "REJECT"

    assert stock["ranking_score"] == 0.0

    assert (
        stock["ranking_classification"]
        == "REJECT"
    )

    assert result["qualified_count"] == 0
    assert result["rejected_count"] == 1

    assert (
        result["rejected"][0]["symbol"]
        == "RISKY"
    )


def test_opportunity_conflict_survives_pipeline():

    technical = {
        "quality": "STRONG",
        "bias": "BULLISH",
    }

    opportunity = {
        "opportunity": "HIGH",
        "conflict": True,
        "leader_score": 95,
    }

    trade_plan = {
        "status": "VALID",
        "reason": None,
        "rr1": 3.0,
        "stop_percent": 2.0,
    }

    stock = build_scanner_record(
        "CONFLICT",
        technical,
        opportunity,
        trade_plan,
    )

    result = rank_scan_results(
        [stock]
    )

    assert stock["decision"] == "REJECT"
    assert stock["ranking_score"] == 0.0

    assert (
        stock["ranking_classification"]
        == "REJECT"
    )

    assert result["qualified_count"] == 0
    assert result["rejected_count"] == 1


def test_watchlist_stays_separate_from_qualified():

    technical = {
        "quality": "WEAK",
        "bias": "NEUTRAL",
    }

    opportunity = {
        "opportunity": "WATCHLIST",
        "conflict": False,
        "leader_score": 90,
    }

    trade_plan = {
        "status": "VALID",
        "reason": None,
        "rr1": 2.0,
        "stop_percent": 4.0,
    }

    stock = build_scanner_record(
        "WATCH",
        technical,
        opportunity,
        trade_plan,
    )

    result = rank_scan_results(
        [stock]
    )

    assert stock["decision"] == "WATCHLIST"

    assert result["qualified_count"] == 0
    assert result["watchlist_count"] == 1

    assert (
        result["watchlist"][0]["symbol"]
        == "WATCH"
    )