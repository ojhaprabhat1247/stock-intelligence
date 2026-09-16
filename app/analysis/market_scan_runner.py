from datetime import datetime

from app.data.scan_data_builder import (
    build_multi_stock_scan_inputs,
)

from app.analysis.multi_stock_scanner import (
    scan_multiple_stocks,
)

from app.analysis.next_session_plan import (
    build_next_session_plans,
)

def run_market_scan(
    symbols: list[str],
    capital: float,
    risk_percent: float,
    period: str = "1y",
    interval: str = "1d",
    current_time: datetime | None = None,
    provider: str = "YAHOO",
    providers: list[str] | None = None,
) -> dict:

    if not isinstance(
        symbols,
        list,
    ):
        raise ValueError(
            "Symbols must be a list."
        )

    try:
        capital = float(
            capital
        )

    except (
        TypeError,
        ValueError,
    ) as error:

        raise ValueError(
            "Capital must be numeric."
        ) from error

    try:
        risk_percent = float(
            risk_percent
        )

    except (
        TypeError,
        ValueError,
    ) as error:

        raise ValueError(
            "Risk percent must be numeric."
        ) from error

    if capital <= 0:
        raise ValueError(
            "Capital must be greater "
            "than zero."
        )

    if risk_percent <= 0:
        raise ValueError(
            "Risk percent must be "
            "greater than zero."
        )

    # =================================================
    # 1. Build Data Layer Inputs
    # =================================================

    build_result = (
        build_multi_stock_scan_inputs(
            symbols=symbols,
            period=period,
            interval=interval,
            current_time=current_time,
            provider=provider,
            providers=providers,
        )
    )

    ready_items = (
        build_result.get(
            "ready",
            [],
        )
    )

    builder_blocked = (
        build_result.get(
            "blocked",
            [],
        )
    )

    # =================================================
    # 2. Nothing Ready
    # =================================================

    if not ready_items:

        return {
            "qualified": [],

            "watchlist": [],

            "rejected": [],

            "blocked": (
                builder_blocked
            ),

            "qualified_count": 0,

            "watchlist_count": 0,

            "rejected_count": 0,

            "blocked_count": len(
                builder_blocked
            ),

            "analyzed_count": 0,

            "total_count": len(
                symbols
            ),

            "builder_ready_count": (
                build_result.get(
                    "ready_count",
                    0,
                )
            ),

            "builder_blocked_count": (
                build_result.get(
                    "blocked_count",
                    len(
                        builder_blocked
                    ),
                )
            ),
        }

    # =================================================
    # 3. Prepare Independent Per-Stock Inputs
    # =================================================

    stocks = []

    for item in ready_items:

        if not isinstance(
            item,
            dict,
        ):
            continue

        stock_record = {
            "symbol": (
                item.get(
                    "symbol"
                )
            ),

            "stock_data": (
                item.get(
                    "stock_data"
                )
            ),

            "market_data": (
                item.get(
                    "market_data"
                )
            ),

            "sector_data": (
                item.get(
                    "sector_data"
                )
            ),

            # IMPORTANT:
            # Old tests/builders did not contain
            # market_session.
            #
            # CLOSED is a safe backward-compatible
            # default because it never converts a
            # missing live quote into a live scan.
            "market_session": (
                item.get(
                    "market_session",
                    "CLOSED",
                )
            ),

            "live_price": (
                item.get(
                    "live_price"
                )
            ),

            # Provider provenance
            "stock_provider": (
                item.get(
                    "stock_provider"
                )
            ),

            "market_provider": (
                item.get(
                    "market_provider"
                )
            ),

            "sector_provider": (
                item.get(
                    "sector_provider"
                )
            ),

            "live_price_provider": (
                item.get(
                    "live_price_provider"
                )
            ),

            # Source timestamps
            "stock_latest_timestamp": (
                item.get(
                    "stock_latest_timestamp"
                )
            ),

            "market_latest_timestamp": (
                item.get(
                    "market_latest_timestamp"
                )
            ),

            "sector_latest_timestamp": (
                item.get(
                    "sector_latest_timestamp"
                )
            ),

            # Fetch timestamps
            "stock_fetched_at": (
                item.get(
                    "stock_fetched_at"
                )
            ),

            "market_fetched_at": (
                item.get(
                    "market_fetched_at"
                )
            ),

            "sector_fetched_at": (
                item.get(
                    "sector_fetched_at"
                )
            ),

            "live_price_fetched_at": (
                item.get(
                    "live_price_fetched_at"
                )
            ),
        }

        stocks.append(
            stock_record
        )

    # =================================================
    # 4. Run Scanner
    # =================================================

    scan_result = (
        scan_multiple_stocks(
            stocks=stocks,
            capital=capital,
            risk_percent=risk_percent,
        )
    )

    scanner_blocked = (
        scan_result.get(
            "blocked",
            [],
        )
    )

    # =================================================
    # 5. Combine Data + Analysis Blocks
    # =================================================

    all_blocked = (
        list(
            builder_blocked
        )
        + list(
            scanner_blocked
        )
    )
   
        # =================================================
    # 6. Build Closed-Market Next Session Plans
    # =================================================

    analyzed_records = (
        list(
            scan_result.get(
                "qualified",
                [],
            )
        )
        + list(
            scan_result.get(
                "watchlist",
                [],
            )
        )
        + list(
            scan_result.get(
                "rejected",
                [],
            )
        )
    )

    closed_records = [
        record
        for record in analyzed_records
        if str(
            record.get(
                "market_session",
                "",
            )
        ).strip().upper()
        in {
            "CLOSED",
            "POST_CLOSE",
        }
    ]

    next_session = (
        build_next_session_plans(
            closed_records
        )
    )
   
   
    # =================================================
    # 6. Final Result
    # =================================================

    return {
        "qualified": (
            scan_result.get(
                "qualified",
                [],
            )
        ),

        "watchlist": (
            scan_result.get(
                "watchlist",
                [],
            )
        ),

        "rejected": (
            scan_result.get(
                "rejected",
                [],
            )
        ),

        "blocked": (
            all_blocked
        ),

        "qualified_count": (
            scan_result.get(
                "qualified_count",
                0,
            )
        ),

        "watchlist_count": (
            scan_result.get(
                "watchlist_count",
                0,
            )
        ),

        "rejected_count": (
            scan_result.get(
                "rejected_count",
                0,
            )
        ),

        "blocked_count": len(
            all_blocked
        ),

        "analyzed_count": (
            scan_result.get(
                "analyzed_count",
                0,
            )
        ),

        "total_count": len(
            symbols
        ),

        "builder_ready_count": (
            build_result.get(
                "ready_count",
                len(
                    ready_items
                ),
            )
        ),

        "next_session": next_session,

        "builder_blocked_count": (
            build_result.get(
                "blocked_count",
                len(
                    builder_blocked
                ),
            )
        ),
    }