from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from app.data.data_errors import (
    DataFreshnessError,
    DataProviderError,
    LiveProviderRequiredError,
)
from app.data.data_quality import normalize_ohlcv
from app.data.live_quote import LiveQuote, validate_live_quote
from app.data.market_clock import (
    get_market_session,
    validate_daily_data_freshness,
    validate_intraday_data_freshness,
)
from app.data.providers.factory import (
    get_live_quote_provider,
    get_market_data_provider,
)


OPEN_SESSIONS = {
    "OPEN",
    "SPECIAL_OPEN",
}


LIVE_PROVIDER_MAP = {
    "ANGEL_ONE": "ANGEL_ONE_WS",
    "ANGEL_ONE_WS": "ANGEL_ONE_WS",
}


@dataclass(frozen=True)
class RoutedMarketData:
    data: pd.DataFrame
    provider: str
    fetched_at: datetime
    latest_timestamp: pd.Timestamp
    is_live_capable: bool


@dataclass(frozen=True)
class RoutedLivePrice:
    price: float
    provider: str
    fetched_at: datetime
    exchange_timestamp: datetime
    freshness_verified: bool


def _provider_names(
    providers: list[str],
) -> list[str]:

    if not isinstance(providers, list):
        raise ValueError(
            "Providers must be a list."
        )

    cleaned = []

    for provider in providers:

        if not isinstance(provider, str):
            raise ValueError(
                "Provider name must be a string."
            )

        name = provider.strip().upper()

        if name and name not in cleaned:
            cleaned.append(name)

    if not cleaned:
        raise ValueError(
            "At least one provider is required."
        )

    return cleaned


def _validate_freshness(
    data: pd.DataFrame,
    exchange: str,
    interval: str,
    current_time: datetime | None,
) -> None:

    latest_timestamp = data.index[-1]

    if interval == "1d":

        try:
            validate_daily_data_freshness(
                latest_data_date=latest_timestamp,
                exchange=exchange,
                current_time=current_time,
            )

        except ValueError as error:
            raise DataFreshnessError(
                str(error)
            ) from error

        return

    try:
        validate_intraday_data_freshness(
            latest_data_timestamp=latest_timestamp,
            exchange=exchange,
            interval=interval,
            current_time=current_time,
        )

    except ValueError as error:
        raise DataFreshnessError(
            str(error)
        ) from error


def route_market_data(
    ticker: str,
    exchange: str,
    providers: list[str],
    period: str = "1y",
    interval: str = "1d",
    current_time: datetime | None = None,
    data_type: str = "STOCK",
    provider_instances: dict | None = None,
    before_request=None,
) -> RoutedMarketData:

    provider_names = _provider_names(
        providers
    )

    session = get_market_session(
        current_time=current_time,
        exchange=exchange,
    )

    if session == "SPECIAL_SESSION_UNSCHEDULED":
        raise DataFreshnessError(
            "SPECIAL SESSION SCHEDULE "
            "UNAVAILABLE: provider routing blocked."
        )

    if data_type not in {
        "STOCK",
        "BENCHMARK",
    }:
        raise ValueError(
            "Data type must be STOCK "
            "or BENCHMARK."
        )

    failure_messages = []
    freshness_errors = []
    provider_errors = []

    live_provider_seen = False

    for provider_name in provider_names:

        # Streaming provider is not an OHLCV provider.
        if provider_name.endswith("_WS"):
            failure_messages.append(
                f"{provider_name}: streaming quote "
                "provider cannot supply OHLCV."
            )
            provider_errors.append(
                failure_messages[-1]
            )
            continue

        try:
            provider = provider_instances.get(provider_name) if provider_instances is not None else None
            if provider is None:
                provider = get_market_data_provider(provider_name)
                if provider_instances is not None:
                    provider_instances[provider_name] = provider

        except Exception as error:

            message = (
                f"{provider_name}: "
                "initialization failed: "
                f"{error}"
            )

            failure_messages.append(message)
            provider_errors.append(message)

            continue

        if provider.supports_live_data:
            live_provider_seen = True

        if (
            session in OPEN_SESSIONS
            and not provider.supports_live_data
        ):

            failure_messages.append(
                f"{provider.name}: "
                "not live-capable."
            )

            continue

        try:

            if before_request is not None:
                before_request()
            if data_type == "STOCK":

                raw_data = provider.get_stock_data(
                    ticker=ticker,
                    period=period,
                    interval=interval,
                )

            else:

                raw_data = provider.get_benchmark_data(
                    ticker=ticker,
                    period=period,
                    interval=interval,
                )

            convention_method = getattr(provider, "timestamp_convention", None)
            convention = convention_method(interval) if callable(convention_method) else "UNKNOWN"
            if convention in {"START", "END"} and interval != "1d":
                from app.technical_v2.bars import BarContract, eligible_bars
                raw_data = eligible_bars(raw_data, BarContract(interval,
                    current_time or datetime.now().astimezone(), convention=convention,
                    mode="LIVE", exchange=exchange, provider=provider.name))
            # Do not let normalization silently resolve conflicting market revisions.
            if isinstance(raw_data.index, pd.DatetimeIndex) and raw_data.index.has_duplicates:
                for _, group in raw_data.groupby(level=0):
                    if len(group.drop_duplicates()) > 1:
                        raise ValueError("Conflicting duplicate candles")
            data = normalize_ohlcv(
                data=raw_data,
                instrument_name=ticker,
            )
            if len(data) != len(raw_data.loc[~raw_data.index.duplicated()]):
                raise ValueError("Invalid core OHLC rows must fail closed")
            data.attrs["timestamp_convention"] = convention
            data.attrs["provider"] = provider.name

            _validate_freshness(
                data=data,
                exchange=exchange,
                interval=interval,
                current_time=current_time,
            )

            fetched_at = (
                current_time
                if current_time is not None
                else datetime.now().astimezone()
            )

            return RoutedMarketData(
                data=data,
                provider=provider.name,
                fetched_at=fetched_at,
                latest_timestamp=pd.Timestamp(
                    data.index[-1]
                ),
                is_live_capable=(
                    provider.supports_live_data
                ),
            )

        except DataFreshnessError as error:

            message = (
                f"{provider.name}: {error}"
            )

            failure_messages.append(message)
            freshness_errors.append(message)

        except Exception as error:

            message = (
                f"{provider.name}: {error}"
            )

            failure_messages.append(message)
            provider_errors.append(message)

    if (
        session in OPEN_SESSIONS
        and not live_provider_seen
    ):
        raise LiveProviderRequiredError(
            "LIVE PROVIDER REQUIRED: "
            f"{exchange} market is {session}, "
            "but no configured provider is "
            "live-capable."
        )

    if (
        freshness_errors
        and not provider_errors
    ):
        raise DataFreshnessError(
            "ALL USABLE PROVIDERS RETURNED "
            f"STALE/INVALID DATA for {ticker}: "
            + " | ".join(freshness_errors)
        )

    failures = (
        " | ".join(failure_messages)
        if failure_messages
        else "No usable provider."
    )

    raise DataProviderError(
        "ALL PROVIDERS FAILED for "
        f"{ticker}: {failures}"
    )


def _live_provider_names(
    providers: list[str],
) -> list[str]:

    normal_names = _provider_names(
        providers
    )

    live_names = []

    for name in normal_names:

        mapped = LIVE_PROVIDER_MAP.get(
            name
        )

        if mapped and mapped not in live_names:
            live_names.append(mapped)

    return live_names


def _ensure_live_service_started(
    provider,
) -> None:
    """
    Start the shared WebSocket service only when required.

    Calling this repeatedly is safe because provider.start()
    is idempotent while its background thread is running.
    """

    if getattr(
        provider,
        "is_running",
        False,
    ):
        return

    start = getattr(
        provider,
        "start",
        None,
    )

    if not callable(start):
        raise RuntimeError(
            "Verified live provider has no "
            "background start method."
        )

    start(
        wait_for_connection=True
    )


def _ensure_ticker_subscription(
    provider,
    ticker: str,
) -> None:

    normalized = str(
        ticker
    ).strip().upper()

    subscribed = set(
        getattr(
            provider,
            "subscribed_tickers",
            (),
        )
    )

    if normalized in subscribed:
        return

    subscribe = getattr(
        provider,
        "subscribe",
        None,
    )

    if not callable(subscribe):
        raise RuntimeError(
            "Verified live provider cannot "
            "subscribe to tickers."
        )

    subscribe(
        normalized
    )


def route_live_price(
    ticker: str,
    exchange: str,
    providers: list[str],
    current_time: datetime | None = None,
) -> RoutedLivePrice:

    session = get_market_session(
        current_time=current_time,
        exchange=exchange,
    )

    if session not in OPEN_SESSIONS:
        raise LiveProviderRequiredError(
            "LIVE PRICE REQUEST BLOCKED: "
            f"{exchange} market session "
            f"is {session}."
        )

    live_provider_names = (
        _live_provider_names(
            providers
        )
    )

    if not live_provider_names:
        raise LiveProviderRequiredError(
            "VERIFIED LIVE QUOTE REQUIRED: "
            "No configured provider has a "
            "verified streaming live-feed "
            f"mapping for {ticker}. "
            "Recommendation blocked."
        )

    failures = []

    for provider_name in live_provider_names:

        try:
            provider = get_live_quote_provider(
                provider_name
            )

            if not getattr(
                provider,
                "supports_verified_live_quote",
                False,
            ):
                raise RuntimeError(
                    "Provider does not support "
                    "verified live quotes."
                )

            _ensure_live_service_started(
                provider
            )

            _ensure_ticker_subscription(
                provider,
                ticker,
            )

            get_quote = getattr(
                provider,
                "get_latest_quote",
                None,
            )

            if not callable(get_quote):
                raise RuntimeError(
                    "Verified live provider cannot "
                    "return LiveQuote objects."
                )

            quote = get_quote(
                ticker
            )

            if not isinstance(
                quote,
                LiveQuote,
            ):
                raise RuntimeError(
                    "Live provider returned an "
                    "invalid quote object."
                )

            #
            # DEFENSE IN DEPTH
            #
            # Provider already validates at receive/read time,
            # but router independently validates before allowing
            # the quote into the recommendation pipeline.
            #
            validate_live_quote(
                quote
            )

            price = float(
                quote.price
            )

            if not pd.notna(price):
                raise ValueError(
                    "Verified live price is NaN."
                )

            if price <= 0:
                raise ValueError(
                    "Verified live price must be "
                    "greater than zero."
                )

            fetched_at = (
                current_time
                if current_time is not None
                else quote.received_at
            )

            return RoutedLivePrice(
                price=price,
                provider=quote.provider,
                fetched_at=fetched_at,
                exchange_timestamp=(
                    quote.exchange_timestamp
                ),
                freshness_verified=True,
            )

        except Exception as error:

            failures.append(
                f"{provider_name}: {error}"
            )

    failure_text = (
        " | ".join(failures)
        if failures
        else "No usable verified live quote."
    )

    raise LiveProviderRequiredError(
        "VERIFIED LIVE QUOTE REQUIRED: "
        f"{exchange} market is {session}, "
        f"but no fresh verified quote is "
        f"available for {ticker}. "
        "Recommendation blocked. "
        f"Failures: {failure_text}"
    )
