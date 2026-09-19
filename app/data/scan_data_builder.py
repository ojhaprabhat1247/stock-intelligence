from datetime import datetime

from app.data.data_alignment import (
    align_scan_data,
)
from app.data.data_errors import (
    DataAlignmentError,
    DataFreshnessError,
    DataProviderError,
    LivePriceRequiredError,
    LiveProviderRequiredError,
)
from app.data.market_clock import (
    get_market_session,
)
from app.data.market_data import (
    build_ticker,
)
from app.data.provider_router import (
    RoutedMarketData,
    route_live_price,
    route_market_data,
)
from app.data.symbol_universe import (
    get_stock_config,
)


OPEN_SESSIONS = {
    "OPEN",
    "SPECIAL_OPEN",
}


def _resolve_provider_chain(
    provider: str = "YAHOO",
    providers: list[str] | None = None,
) -> list[str]:

    if providers is not None:

        if not isinstance(
            providers,
            list,
        ):
            raise ValueError(
                "Providers must be a list."
            )

        cleaned = []

        for item in providers:

            if not isinstance(
                item,
                str,
            ):
                raise ValueError(
                    "Provider name must "
                    "be a string."
                )

            name = (
                item
                .strip()
                .upper()
            )

            if (
                name
                and name not in cleaned
            ):
                cleaned.append(name)

        if not cleaned:
            raise ValueError(
                "At least one provider "
                "is required."
            )

        return cleaned

    if not isinstance(
        provider,
        str,
    ):
        raise ValueError(
            "Provider name must "
            "be a string."
        )

    provider = (
        provider
        .strip()
        .upper()
    )

    if not provider:
        raise ValueError(
            "Provider name cannot "
            "be empty."
        )

    return [provider]


def _copy_routed_result(
    result: RoutedMarketData,
) -> RoutedMarketData:

    return RoutedMarketData(
        data=result.data.copy(),
        provider=result.provider,
        fetched_at=result.fetched_at,
        latest_timestamp=(
            result.latest_timestamp
        ),
        is_live_capable=(
            result.is_live_capable
        ),
    )


def _benchmark_cache_key(
    exchange: str,
    ticker: str,
    providers: list[str],
    period: str,
    interval: str,
) -> tuple:

    return (
        exchange.strip().upper(),
        ticker.strip(),
        tuple(providers),
        period,
        interval,
    )


def _get_routed_benchmark(
    ticker: str,
    exchange: str,
    providers: list[str],
    period: str,
    interval: str,
    current_time: datetime | None,
    benchmark_cache: dict | None,
) -> RoutedMarketData:

    key = _benchmark_cache_key(
        exchange=exchange,
        ticker=ticker,
        providers=providers,
        period=period,
        interval=interval,
    )

    if (
        benchmark_cache is not None
        and key in benchmark_cache
    ):
        return _copy_routed_result(
            benchmark_cache[key]
        )

    result = route_market_data(
        ticker=ticker,
        exchange=exchange,
        providers=providers,
        period=period,
        interval=interval,
        current_time=current_time,
        data_type="BENCHMARK",
    )

    if benchmark_cache is not None:

        benchmark_cache[key] = (
            _copy_routed_result(
                result
            )
        )

    return _copy_routed_result(
        result
    )


def build_stock_scan_input(
    symbol: str,
    period: str = "1y",
    interval: str = "1d",
    current_time: datetime | None = None,
    provider: str = "YAHOO",
    providers: list[str] | None = None,
    benchmark_cache: dict | None = None,
    technical_version: str = "LEGACY",
) -> dict:

    if technical_version == "V2":
        from app.technical_v2.data_builder import build_input
        return build_input(symbol, period, interval, current_time, provider, providers, benchmark_cache)
    if technical_version != "LEGACY":
        raise ValueError("Unknown technical version")

    config = get_stock_config(
        symbol
    )

    exchange = config[
        "exchange"
    ]

    provider_chain = (
        _resolve_provider_chain(
            provider=provider,
            providers=providers,
        )
    )

    ticker = build_ticker(
        symbol=config["symbol"],
        exchange=exchange,
    )

    market_session = (
        get_market_session(
            current_time=current_time,
            exchange=exchange,
        )
    )

    # ---------------------------------
    # 1. Stock OHLCV
    # ---------------------------------

    stock_result = (
        route_market_data(
            ticker=ticker,
            exchange=exchange,
            providers=provider_chain,
            period=period,
            interval=interval,
            current_time=current_time,
            data_type="STOCK",
        )
    )

    # ---------------------------------
    # 2. Market benchmark
    # ---------------------------------

    market_result = (
        _get_routed_benchmark(
            ticker=config[
                "market_benchmark"
            ],
            exchange=exchange,
            providers=provider_chain,
            period=period,
            interval=interval,
            current_time=current_time,
            benchmark_cache=(
                benchmark_cache
            ),
        )
    )

    # ---------------------------------
    # 3. Sector benchmark
    # ---------------------------------

    sector_result = (
        _get_routed_benchmark(
            ticker=config[
                "sector_benchmark"
            ],
            exchange=exchange,
            providers=provider_chain,
            period=period,
            interval=interval,
            current_time=current_time,
            benchmark_cache=(
                benchmark_cache
            ),
        )
    )

    # ---------------------------------
    # 4. Timestamp alignment
    # ---------------------------------

    try:
        (
            stock_data,
            market_data,
            sector_data,
        ) = align_scan_data(
            stock_data=(
                stock_result.data
            ),
            market_data=(
                market_result.data
            ),
            sector_data=(
                sector_result.data
            ),
            period=period,
            interval=interval,
        )

    except DataAlignmentError:
        raise

    except Exception as error:
        raise DataAlignmentError(
            "Unable to align scan data: "
            f"{error}"
        ) from error

    # ---------------------------------
    # 5. Live/LTP routing
    # ---------------------------------

    live_price = None
    live_price_provider = None
    live_price_fetched_at = None
    live_price_exchange_timestamp = None
    live_price_freshness_verified = False

    if market_session in OPEN_SESSIONS:

        try:
            live_result = route_live_price(
                ticker=ticker,
                exchange=exchange,
                providers=provider_chain,
                current_time=current_time,
            )

            if (
                live_result.freshness_verified
                is not True
            ):
                raise LivePriceRequiredError(
                    "Verified live quote flag "
                    "is not true."
                )

            exchange_timestamp = getattr(
                live_result,
                "exchange_timestamp",
                None,
            )

            if exchange_timestamp is None:
                raise LivePriceRequiredError(
                    "Verified live quote has no "
                    "exchange timestamp."
                )

            if not isinstance(
                exchange_timestamp,
                datetime,
            ):
                raise LivePriceRequiredError(
                    "Live quote exchange timestamp "
                    "is invalid."
                )

            if (
                exchange_timestamp.tzinfo
                is None
                or exchange_timestamp.utcoffset()
                is None
            ):
                raise LivePriceRequiredError(
                    "Live quote exchange timestamp "
                    "must be timezone-aware."
                )

            price = float(
                live_result.price
            )

            if (
                price != price
                or price == float("inf")
                or price == float("-inf")
                or price <= 0
            ):
                raise LivePriceRequiredError(
                    "Verified live price must be "
                    "finite and greater than zero."
                )

            provider_name = str(
                live_result.provider
            ).strip()

            if not provider_name:
                raise LivePriceRequiredError(
                    "Verified live quote provider "
                    "is missing."
                )

            fetched_at = getattr(
                live_result,
                "fetched_at",
                None,
            )

            if not isinstance(
                fetched_at,
                datetime,
            ):
                raise LivePriceRequiredError(
                    "Verified live quote fetched "
                    "timestamp is invalid."
                )

            if (
                fetched_at.tzinfo is None
                or fetched_at.utcoffset() is None
            ):
                raise LivePriceRequiredError(
                    "Verified live quote fetched "
                    "timestamp must be "
                    "timezone-aware."
                )

        except Exception as error:
            raise LivePriceRequiredError(
                "LIVE PRICE REQUIRED: "
                f"{config['symbol']} cannot "
                "produce an open-market scan "
                "without a verified live price. "
                f"{error}"
            ) from error

        live_price = price

        live_price_provider = (
            provider_name
        )

        live_price_fetched_at = (
            fetched_at
        )

        live_price_exchange_timestamp = (
            exchange_timestamp
        )

        live_price_freshness_verified = True

    # ---------------------------------
    # 6. Final scan input
    # ---------------------------------

    return {
        "symbol": config[
            "symbol"
        ],

        "exchange": exchange,

        "sector": config[
            "sector"
        ],

        "market_benchmark": config[
            "market_benchmark"
        ],

        "sector_benchmark": config[
            "sector_benchmark"
        ],

        "market_session": (
            market_session
        ),

        "provider_chain": (
            provider_chain.copy()
        ),

        # Backward compatibility:
        # legacy provider means stock source.
        "provider": (
            stock_result.provider
        ),

        "stock_provider": (
            stock_result.provider
        ),

        "market_provider": (
            market_result.provider
        ),

        "sector_provider": (
            sector_result.provider
        ),

        "stock_provider_live": (
            stock_result
            .is_live_capable
        ),

        "market_provider_live": (
            market_result
            .is_live_capable
        ),

        "sector_provider_live": (
            sector_result
            .is_live_capable
        ),

        "stock_fetched_at": (
            stock_result.fetched_at
        ),

        "market_fetched_at": (
            market_result.fetched_at
        ),

        "sector_fetched_at": (
            sector_result.fetched_at
        ),

        "stock_latest_timestamp": (
            stock_result
            .latest_timestamp
        ),

        "market_latest_timestamp": (
            market_result
            .latest_timestamp
        ),

        "sector_latest_timestamp": (
            sector_result
            .latest_timestamp
        ),

        "live_price": (
            live_price
        ),

        "live_price_provider": (
            live_price_provider
        ),

        "live_price_fetched_at": (
            live_price_fetched_at
        ),

                "live_price_exchange_timestamp": (
            live_price_exchange_timestamp
        ),

        "live_price_freshness_verified": (
            live_price_freshness_verified
        ),
        
        "stock_data": (
            stock_data
        ),

        "market_data": (
            market_data
        ),

        "sector_data": (
            sector_data
        ),
    }


def _classify_build_error(
    error: Exception,
) -> str:

    if isinstance(
        error,
        LivePriceRequiredError,
    ):
        return (
            "LIVE_PRICE_REQUIRED"
        )

    if isinstance(
        error,
        LiveProviderRequiredError,
    ):
        return (
            "LIVE_PROVIDER_REQUIRED"
        )

    if isinstance(
        error,
        DataFreshnessError,
    ):
        return (
            "DATA_FRESHNESS_ERROR"
        )

    if isinstance(
        error,
        DataAlignmentError,
    ):
        return (
            "DATA_ALIGNMENT_ERROR"
        )

    if isinstance(
        error,
        DataProviderError,
    ):
        return (
            "DATA_PROVIDER_ERROR"
        )

    return "DATA_BUILD_ERROR"


def build_multi_stock_scan_inputs(
    symbols: list[str],
    period: str = "1y",
    interval: str = "1d",
    current_time: datetime | None = None,
    provider: str = "YAHOO",
    providers: list[str] | None = None,
    technical_version: str = "LEGACY",
) -> dict:

    if not isinstance(
        symbols,
        list,
    ):
        raise ValueError(
            "Symbols must be a list."
        )

    provider_chain = (
        _resolve_provider_chain(
            provider=provider,
            providers=providers,
        )
    )

    ready = []
    blocked = []

    # Request-level cache only.
    benchmark_cache = {}

    for symbol in dict.fromkeys(str(value).strip().upper() for value in symbols):

        try:
            item = (
                build_stock_scan_input(
                    symbol=symbol,
                    period=period,
                    interval=interval,
                    current_time=(
                        current_time
                    ),
                    providers=(
                        provider_chain
                    ),
                    benchmark_cache=(
                        benchmark_cache
                    ),
                    **({"technical_version":"V2"} if technical_version == "V2" else {}),
                )
            )

            ready.append(
                item
            )

        except Exception as error:

            blocked.append({
                "symbol": (
                    str(symbol)
                    .strip()
                    .upper()
                ),

                "status": "BLOCKED",

                "reason": (
                    _classify_build_error(
                        error
                    )
                ),

                "error": str(
                    error
                ),
            })

    return {
        "ready": ready,

        "blocked": blocked,

        "ready_count": len(
            ready
        ),

        "blocked_count": len(
            blocked
        ),

        "total_count": len(
            symbols
        ),
    }
