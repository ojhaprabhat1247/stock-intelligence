from app.analysis.scan_pipeline import (
    build_scan_record,
)

from app.analysis.scanner import (
    rank_scan_results,
)


def _normalize_symbol(
    value,
) -> str:

    return (
        str(
            value
            if value
            is not None
            else ""
        )
        .strip()
        .upper()
    )


def _blocked_record(
    symbol,
    reason: str,
    error: str | None = None,
) -> dict:

    record = {
        "symbol": symbol,
        "status": "BLOCKED",
        "reason": reason,
    }

    if error is not None:
        record[
            "error"
        ] = error

    return record


def scan_multiple_stocks(
    stocks: list[dict],
    market_data=None,
    capital: float | None = None,
    risk_percent: float | None = None,
) -> dict:

    if not isinstance(
        stocks,
        list,
    ):
        raise ValueError(
            "Stocks must be a list."
        )

    if capital is None:
        raise ValueError(
            "Capital is required."
        )

    if risk_percent is None:
        raise ValueError(
            "Risk percent is required."
        )

    capital = float(
        capital
    )

    risk_percent = float(
        risk_percent
    )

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

    scan_records = []
    blocked = []

    for stock in stocks:

        if not isinstance(
            stock,
            dict,
        ):

            blocked.append(
                _blocked_record(
                    symbol=None,
                    reason=(
                        "INVALID_STOCK_RECORD"
                    ),
                )
            )

            continue

        symbol = (
            _normalize_symbol(
                stock.get(
                    "symbol"
                )
            )
        )

        if not symbol:

            blocked.append(
                _blocked_record(
                    symbol=None,
                    reason=(
                        "MISSING_SYMBOL"
                    ),
                )
            )

            continue

        stock_data = (
            stock.get(
                "stock_data"
            )
        )

        # New architecture:
        # use each stock's aligned
        # market benchmark.
        item_market_data = (
            stock.get(
                "market_data"
            )
        )

        # Legacy fallback only.
        if (
            item_market_data
            is None
        ):
            item_market_data = (
                market_data
            )

        sector_data = (
            stock.get(
                "sector_data"
            )
        )

        market_session = (
            stock.get(
                "market_session",
                "CLOSED",
            )
        )

        live_price = (
            stock.get(
                "live_price"
            )
        )

        if stock_data is None:

            blocked.append(
                _blocked_record(
                    symbol=symbol,
                    reason=(
                        "MISSING_STOCK_DATA"
                    ),
                )
            )

            continue

        if item_market_data is None and not stock.get("technical_options"):

            blocked.append(
                _blocked_record(
                    symbol=symbol,
                    reason=(
                        "MISSING_MARKET_DATA"
                    ),
                )
            )

            continue

        if sector_data is None and not stock.get("technical_options"):

            blocked.append(
                _blocked_record(
                    symbol=symbol,
                    reason=(
                        "MISSING_SECTOR_DATA"
                    ),
                )
            )

            continue

        if (
            market_session
            in {
                "OPEN",
                "SPECIAL_OPEN",
            }
            and live_price
            is None
        ):

            blocked.append(
                _blocked_record(
                    symbol=symbol,
                    reason=(
                        "LIVE_PRICE_REQUIRED"
                    ),
                )
            )

            continue

        data_sources = {
            "stock": (
                stock.get(
                    "stock_provider"
                )
            ),

            "market": (
                stock.get(
                    "market_provider"
                )
            ),

            "sector": (
                stock.get(
                    "sector_provider"
                )
            ),

            "live_price": (
                stock.get(
                    "live_price_provider"
                )
            ),
        }

        data_timestamps = {
            "stock": (
                stock.get(
                    "stock_latest_timestamp"
                )
            ),

            "market": (
                stock.get(
                    "market_latest_timestamp"
                )
            ),

            "sector": (
                stock.get(
                    "sector_latest_timestamp"
                )
            ),

            "stock_fetched_at": (
                stock.get(
                    "stock_fetched_at"
                )
            ),

            "market_fetched_at": (
                stock.get(
                    "market_fetched_at"
                )
            ),

            "sector_fetched_at": (
                stock.get(
                    "sector_fetched_at"
                )
            ),

            "live_price_fetched_at": (
                stock.get(
                    "live_price_fetched_at"
                )
            ),
        }

        try:
            record = (
                build_scan_record(
                    symbol=symbol,
                    stock_data=(
                        stock_data
                    ),
                    market_data=(
                        item_market_data
                    ),
                    sector_data=(
                        sector_data
                    ),
                    capital=capital,
                    risk_percent=(
                        risk_percent
                    ),
                    market_session=(
                        market_session
                    ),
                    live_price=(
                        live_price
                    ),
                    data_sources=(
                        data_sources
                    ),
                    data_timestamps=(
                        data_timestamps
                    ),
                    **({"technical_options":stock["technical_options"]} if stock.get("technical_options") else {}),
                )
            )

            scan_records.append(
                record
            )

        except Exception as error:

            blocked.append(
                _blocked_record(
                    symbol=symbol,
                    reason=(
                        "ANALYSIS_ERROR"
                    ),
                    error=str(
                        error
                    ),
                )
            )

    ranked = (
        rank_scan_results(
            scan_records
        )
    )

    return {
        "qualified": (
            ranked[
                "qualified"
            ]
        ),

        "watchlist": (
            ranked[
                "watchlist"
            ]
        ),

        "rejected": (
            ranked[
                "rejected"
            ]
        ),

        "blocked": (
            blocked
        ),

        "qualified_count": (
            ranked[
                "qualified_count"
            ]
        ),

        "watchlist_count": (
            ranked[
                "watchlist_count"
            ]
        ),

        "rejected_count": (
            ranked[
                "rejected_count"
            ]
        ),

        "blocked_count": len(
            blocked
        ),

        "analyzed_count": len(
            scan_records
        ),

        "total_count": len(
            stocks
        ),
    }
