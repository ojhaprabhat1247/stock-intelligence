from app.analysis.market_scan_runner import (
    run_market_scan,
)

from app.data.symbol_universe import (
    get_all_symbols,
)


def print_section(
    title: str,
    items: list[dict],
) -> None:

    print()
    print("=" * 70)
    print(title)
    print("=" * 70)

    if not items:
        print("None")
        return

    for index, item in enumerate(
        items,
        start=1,
    ):
        print()

        print(
            f"{index}. "
            f"{item.get('symbol')}"
        )

        print(
            "Decision :",
            item.get("decision_state", item.get("decision"))
        )

        print(
            "Ranking  :",
            item.get(
                "ranking_score"
            )
        )

        print(
            "Class    :",
            item.get(
                "ranking_classification"
            )
        )

        print(
            "Leader   :",
            item.get(
                "leader_score"
            )
        )

        print(
            "Technical:",
            item.get(
                "technical_bias"
            ),
            "/",
            item.get(
                "technical_quality"
            ),
        )

        print(
            "Opportunity:",
            item.get(
                "opportunity_state"
            )
        )

        trade_plan = (
            item.get(
                "trade_plan"
            )
            or {}
        )

        print(
            "Entry    :",
            trade_plan.get(
                "entry_price"
            )
        )

        print(
            "Stop     :",
            trade_plan.get(
                "stop_price"
            )
        )

        print(
            "Target 1 :",
            trade_plan.get(
                "target1"
            )
        )

        print(
            "Target 2 :",
            trade_plan.get(
                "target2"
            )
        )

        print(
            "Quantity :",
            trade_plan.get(
                "quantity"
            )
        )


def print_blocked(
    items: list[dict],
) -> None:

    print()
    print("=" * 70)
    print("BLOCKED")
    print("=" * 70)

    if not items:
        print("None")
        return

    for item in items:

        print()

        print(
            "Symbol :",
            item.get("symbol")
        )

        print(
            "Reason :",
            item.get("reason")
        )

        if item.get("error"):
            print(
                "Error  :",
                item.get("error")
            )


def print_next_session_section(
    title: str,
    items: list[dict],
) -> None:

    print()
    print("=" * 70)
    print(title)
    print("=" * 70)

    if not items:
        print("None")
        return

    for index, item in enumerate(
        items,
        start=1,
    ):
        print()

        print(
            f"{index}. "
            f"{item.get('symbol')}"
        )

        print(
            "Plan State :",
            item.get(
                "plan_state"
            )
        )

        print(
            "Reason     :",
            item.get(
                "reason"
            )
        )

        print(
            "Previous   :",
            item.get(
                "source_decision"
            )
        )

        print(
            "Technical  :",
            item.get(
                "technical_bias"
            ),
            "/",
            item.get(
                "technical_quality"
            ),
        )

        print(
            "Opportunity:",
            item.get(
                "opportunity_state"
            )
        )

        print(
            "Ranking    :",
            item.get(
                "ranking_score"
            )
        )

        print(
            "Class      :",
            item.get(
                "ranking_classification"
            )
        )

        print(
            "Leader     :",
            item.get(
                "leader_score"
            )
        )

        print(
            "Reference  :",
            item.get(
                "reference_price"
            )
        )

        print(
            "Entry Plan :",
            item.get(
                "planned_entry_price"
            )
        )

        print(
            "Stop Plan  :",
            item.get(
                "planned_stop_price"
            )
        )

        print(
            "Target 1   :",
            item.get(
                "planned_target1"
            )
        )

        print(
            "Target 2   :",
            item.get(
                "planned_target2"
            )
        )

        print(
            "Quantity   :",
            item.get(
                "planned_quantity"
            )
        )

        print(
            "RR1        :",
            item.get(
                "rr1"
            )
        )

        requires_live = (
            item.get(
                "requires_live_revalidation"
            )
            is True
        )

        print(
            "Live Check :",
            (
                "REQUIRED"
                if requires_live
                else "NO"
            )
        )


def print_next_session_plan(
    next_session: dict,
) -> None:

    print()
    print("=" * 70)
    print("NEXT TRADING SESSION PLAN")
    print("=" * 70)

    print(
        "Ready for revalidation :",
        next_session.get(
            "ready_count",
            0,
        )
    )

    print(
        "Watch next session     :",
        next_session.get(
            "watch_count",
            0,
        )
    )

    print(
        "Avoid next session     :",
        next_session.get(
            "avoid_count",
            0,
        )
    )

    print(
        "No valid setup         :",
        next_session.get(
            "no_setup_count",
            0,
        )
    )

    print(
        "Blocked                :",
        next_session.get(
            "blocked_count",
            0,
        )
    )

    print()
    print(
        "IMPORTANT: Closed-market plans are not "
        "automatic BUY signals."
    )

    print(
        "A fresh market-open price must "
        "revalidate the setup."
    )

    print_next_session_section(
        "NEXT SESSION - READY FOR REVALIDATION",
        next_session.get(
            "ready_for_revalidation",
            [],
        ),
    )

    print_next_session_section(
        "NEXT SESSION - WATCH",
        next_session.get(
            "watch_next_session",
            [],
        ),
    )

    print_next_session_section(
        "NEXT SESSION - AVOID",
        next_session.get(
            "avoid_next_session",
            [],
        ),
    )

    print_next_session_section(
        "NEXT SESSION - NO VALID SETUP",
        next_session.get(
            "no_valid_setup",
            [],
        ),
    )

    print_next_session_section(
        "NEXT SESSION - BLOCKED",
        next_session.get(
            "blocked",
            [],
        ),
    )


def main():

    symbols = get_all_symbols()

    print()
    print("=" * 70)
    print(
        "STOCK INTELLIGENCE - REAL MARKET SCAN"
    )
    print("=" * 70)

    print(
        "Stocks:",
        ", ".join(symbols)
    )

    result = run_market_scan(
    symbols=symbols,
    capital=100000,
    risk_percent=0.5,
    period="1y",
    interval="1d",
    provider="ANGEL_ONE",
    use_announcements=True,
    deep_attachments=False,
)

    print()
    print("=" * 70)
    print("SCAN SUMMARY")
    print("=" * 70)

    print(
        "Total     :",
        result["total_count"]
    )

    print(
        "Analyzed  :",
        result["analyzed_count"]
    )

    print(
        "Ready     :",
        len(result.get("execution_buckets", {}).get("ready", []))
    )

    print(
        "Waiting   :",
        len(result.get("execution_buckets", {}).get("wait", []))
    )

    print(
        "Avoid     :",
        len(result.get("execution_buckets", {}).get("avoid", []))
    )

    print(
        "Blocked   :",
        len(result.get("execution_buckets", {}).get("blocked", result["blocked"]))
    )

    print_section(
        "FINAL BUY_READY",
        result.get("execution_buckets", {}).get("ready", []),
    )

    print_section(
        "FINAL WAIT / WATCH",
        result.get("execution_buckets", {}).get("wait", []),
    )

    print_section(
        "FINAL AVOID / NO VALID SETUP",
        result.get("execution_buckets", {}).get("avoid", []) + result.get("execution_buckets", {}).get("no_setup", []),
    )

    print_blocked(
        result.get("execution_buckets", {}).get("blocked", result["blocked"])
    )

    next_session = (
        result.get(
            "next_session"
        )
    )

    if isinstance(
        next_session,
        dict,
    ):
        print_next_session_plan(
            next_session
        )


if __name__ == "__main__":
    main()
