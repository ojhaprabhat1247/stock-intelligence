import pytest

from app.analysis.scanner import (
    rank_scan_results,
)


def test_scanner_groups_results_correctly():

    results = [
        {
            "symbol": "AAA",
            "decision": "QUALIFIED",
            "leader_score": 80,
            "ranking_score": 75,
            "rr1": 2.5,
        },
        {
            "symbol": "BBB",
            "decision": "WATCHLIST",
            "leader_score": 60,
            "ranking_score": 55,
            "rr1": 0,
        },
        {
            "symbol": "CCC",
            "decision": "REJECT",
            "leader_score": 40,
            "ranking_score": 30,
            "rr1": 0,
        },
    ]

    output = rank_scan_results(
        results
    )

    assert output["qualified_count"] == 1
    assert output["watchlist_count"] == 1
    assert output["rejected_count"] == 1
    assert output["total_count"] == 3


def test_qualified_results_are_ranked_by_ranking_score():

    results = [
        {
            "symbol": "AAA",
            "decision": "QUALIFIED",
            "leader_score": 95,
            "ranking_score": 70,
            "rr1": 3.0,
        },
        {
            "symbol": "BBB",
            "decision": "QUALIFIED",
            "leader_score": 80,
            "ranking_score": 90,
            "rr1": 2.0,
        },
        {
            "symbol": "CCC",
            "decision": "QUALIFIED",
            "leader_score": 85,
            "ranking_score": 80,
            "rr1": 2.5,
        },
    ]

    output = rank_scan_results(
        results
    )

    ranked = output["qualified"]

    assert ranked[0]["symbol"] == "BBB"
    assert ranked[1]["symbol"] == "CCC"
    assert ranked[2]["symbol"] == "AAA"


def test_leader_score_breaks_ranking_score_tie():

    results = [
        {
            "symbol": "AAA",
            "decision": "QUALIFIED",
            "leader_score": 80,
            "ranking_score": 90,
            "rr1": 3.0,
        },
        {
            "symbol": "BBB",
            "decision": "QUALIFIED",
            "leader_score": 90,
            "ranking_score": 90,
            "rr1": 2.0,
        },
    ]

    output = rank_scan_results(
        results
    )

    ranked = output["qualified"]

    assert ranked[0]["symbol"] == "BBB"
    assert ranked[1]["symbol"] == "AAA"


def test_rr_breaks_remaining_tie():

    results = [
        {
            "symbol": "AAA",
            "decision": "QUALIFIED",
            "leader_score": 90,
            "ranking_score": 90,
            "rr1": 2.0,
        },
        {
            "symbol": "BBB",
            "decision": "QUALIFIED",
            "leader_score": 90,
            "ranking_score": 90,
            "rr1": 3.0,
        },
    ]

    output = rank_scan_results(
        results
    )

    ranked = output["qualified"]

    assert ranked[0]["symbol"] == "BBB"
    assert ranked[1]["symbol"] == "AAA"


def test_watchlist_results_are_ranked():

    results = [
        {
            "symbol": "AAA",
            "decision": "WATCHLIST",
            "leader_score": 90,
            "ranking_score": 60,
        },
        {
            "symbol": "BBB",
            "decision": "WATCHLIST",
            "leader_score": 70,
            "ranking_score": 80,
        },
        {
            "symbol": "CCC",
            "decision": "WATCHLIST",
            "leader_score": 80,
            "ranking_score": 70,
        },
    ]

    output = rank_scan_results(
        results
    )

    ranked = output["watchlist"]

    assert ranked[0]["symbol"] == "BBB"
    assert ranked[1]["symbol"] == "CCC"
    assert ranked[2]["symbol"] == "AAA"


def test_rejected_stock_never_enters_qualified():

    results = [
        {
            "symbol": "RISKY",
            "decision": "REJECT",
            "leader_score": 100,
            "ranking_score": 100,
            "rr1": 5.0,
        },
        {
            "symbol": "SAFE",
            "decision": "QUALIFIED",
            "leader_score": 80,
            "ranking_score": 75,
            "rr1": 2.0,
        },
    ]

    output = rank_scan_results(
        results
    )

    assert output["qualified_count"] == 1
    assert output["rejected_count"] == 1

    assert (
        output["qualified"][0]["symbol"]
        == "SAFE"
    )

    assert (
        output["rejected"][0]["symbol"]
        == "RISKY"
    )


def test_missing_ranking_score_defaults_to_zero():

    results = [
        {
            "symbol": "AAA",
            "decision": "QUALIFIED",
            "leader_score": 50,
            "rr1": 2.0,
        }
    ]

    output = rank_scan_results(
        results
    )

    assert (
        output["qualified"][0][
            "ranking_score"
        ]
        == 0.0
    )


def test_unknown_decision_goes_to_rejected():

    results = [
        {
            "symbol": "AAA",
            "decision": "UNKNOWN",
            "ranking_score": 100,
        }
    ]

    output = rank_scan_results(
        results
    )

    assert output["qualified_count"] == 0
    assert output["rejected_count"] == 1

    assert (
        output["rejected"][0]["symbol"]
        == "AAA"
    )


def test_empty_scan_results():

    output = rank_scan_results(
        []
    )

    assert output["total_count"] == 0
    assert output["qualified_count"] == 0
    assert output["watchlist_count"] == 0
    assert output["rejected_count"] == 0

    assert output["qualified"] == []
    assert output["watchlist"] == []
    assert output["rejected"] == []


def test_invalid_results_type_raises_error():

    with pytest.raises(ValueError):

        rank_scan_results(
            {
                "symbol": "AAA"
            }
        )