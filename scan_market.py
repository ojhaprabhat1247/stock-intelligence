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
            item.get("decision")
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

        print(
            "Entry    :",
            item.get(
                "entry_price"
            )
        )

        print(
            "Stop     :",
            item.get(
                "stop_price"
            )
        )

        print(
            "Target 1 :",
            item.get(
                "target1"
            )
        )

        print(
            "Target 2 :",
            item.get(
                "target2"
            )
        )

        print(
            "Quantity :",
            item.get(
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


def main():

    symbols = get_all_symbols()

    print()
    print("=" * 70)
    print("STOCK INTELLIGENCE - REAL MARKET SCAN")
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
        "Qualified :",
        result["qualified_count"]
    )

    print(
        "Watchlist :",
        result["watchlist_count"]
    )

    print(
        "Rejected  :",
        result["rejected_count"]
    )

    print(
        "Blocked   :",
        result["blocked_count"]
    )

    print_section(
        "QUALIFIED",
        result["qualified"],
    )

    print_section(
        "WATCHLIST",
        result["watchlist"],
    )

    print_section(
        "REJECTED",
        result["rejected"],
    )

    print_blocked(
        result["blocked"]
    )


if __name__ == "__main__":
    main()