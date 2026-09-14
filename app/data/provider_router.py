from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from app.data.data_errors import (
    DataFreshnessError,
    DataProviderError,
    LiveProviderRequiredError,
)
from app.data.data_quality import (
    normalize_ohlcv,
)
from app.data.market_clock import (
    get_market_session,
    validate_daily_data_freshness,
    validate_intraday_data_freshness,
)
from app.data.providers.factory import (
    get_market_data_provider,
)


OPEN_SESSIONS = {
    "OPEN",
    "SPECIAL_OPEN",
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


def _provider_names(
    providers: list[str],
) -> list[str]:

    if not isinstance(
        providers,
        list,
    ):
        raise ValueError(
            "Providers must be a list."
        )

    cleaned = []

    for provider in providers:

        if not isinstance(
            provider,
            str,
        ):
            raise ValueError(
                "Provider name must be a string."
            )

        name = (
            provider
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
            "At least one provider is required."
        )

    return cleaned


def _validate_freshness(
    data: pd.DataFrame,
    exchange: str,
    interval: str,
    current_time: datetime | None,
) -> None:

    latest_timestamp = (
        data.index[-1]
    )

    if interval == "1d":

        try:
            validate_daily_data_freshness(
                latest_data_date=(
                    latest_timestamp
                ),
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
            latest_data_timestamp=(
                latest_timestamp
            ),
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
) -> RoutedMarketData:

    provider_names = (
        _provider_names(
            providers
        )
    )

    session = get_market_session(
        current_time=current_time,
        exchange=exchange,
    )

    if (
        session
        == "SPECIAL_SESSION_UNSCHEDULED"
    ):
        raise DataFreshnessError(
            "SPECIAL SESSION SCHEDULE "
            "UNAVAILABLE: provider routing "
            "blocked."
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

        try:
            provider = (
                get_market_data_provider(
                    provider_name
                )
            )

        except Exception as error:

            message = (
                f"{provider_name}: "
                "initialization failed: "
                f"{error}"
            )

            failure_messages.append(
                message
            )

            provider_errors.append(
                message
            )

            continue

        if provider.supports_live_data:
            live_provider_seen = True

        if (
            session in OPEN_SESSIONS
            and not (
                provider
                .supports_live_data
            )
        ):

            failure_messages.append(
                f"{provider.name}: "
                "not live-capable."
            )

            continue

        try:

            if data_type == "STOCK":

                raw_data = (
                    provider
                    .get_stock_data(
                        ticker=ticker,
                        period=period,
                        interval=interval,
                    )
                )

            else:

                raw_data = (
                    provider
                    .get_benchmark_data(
                        ticker=ticker,
                        period=period,
                        interval=interval,
                    )
                )

            data = normalize_ohlcv(
                data=raw_data,
                instrument_name=ticker,
            )

            _validate_freshness(
                data=data,
                exchange=exchange,
                interval=interval,
                current_time=current_time,
            )

            fetched_at = (
                current_time
                if current_time
                is not None
                else datetime.now()
                .astimezone()
            )

            return RoutedMarketData(
                data=data,
                provider=provider.name,
                fetched_at=fetched_at,
                latest_timestamp=(
                    pd.Timestamp(
                        data.index[-1]
                    )
                ),
                is_live_capable=(
                    provider
                    .supports_live_data
                ),
            )

        except DataFreshnessError as error:

            message = (
                f"{provider.name}: "
                f"{error}"
            )

            failure_messages.append(
                message
            )

            freshness_errors.append(
                message
            )

        except Exception as error:

            message = (
                f"{provider.name}: "
                f"{error}"
            )

            failure_messages.append(
                message
            )

            provider_errors.append(
                message
            )

    if (
        session in OPEN_SESSIONS
        and not live_provider_seen
    ):
        raise LiveProviderRequiredError(
            "LIVE PROVIDER REQUIRED: "
            f"{exchange} market is "
            f"{session}, but no configured "
            "provider is live-capable."
        )

    if (
        freshness_errors
        and not provider_errors
    ):
        raise DataFreshnessError(
            "ALL USABLE PROVIDERS RETURNED "
            f"STALE/INVALID DATA for {ticker}: "
            + " | ".join(
                freshness_errors
            )
        )

    failures = (
        " | ".join(
            failure_messages
        )
        if failure_messages
        else "No usable provider."
    )

    raise DataProviderError(
        "ALL PROVIDERS FAILED for "
        f"{ticker}: {failures}"
    )


def route_live_price(
    ticker: str,
    exchange: str,
    providers: list[str],
    current_time: datetime | None = None,
) -> RoutedLivePrice:

    provider_names = (
        _provider_names(
            providers
        )
    )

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

    failures = []

    capable_provider_seen = False

    for provider_name in provider_names:

        try:
            provider = (
                get_market_data_provider(
                    provider_name
                )
            )

        except Exception as error:

            failures.append(
                f"{provider_name}: "
                "initialization failed: "
                f"{error}"
            )

            continue

        if not (
            provider
            .supports_live_data
        ):

            failures.append(
                f"{provider.name}: "
                "not live-data capable."
            )

            continue

        if not (
            provider
            .supports_live_price
        ):

            failures.append(
                f"{provider.name}: "
                "live price not supported."
            )

            continue

        capable_provider_seen = True

        try:
            price = float(
                provider.get_live_price(
                    ticker=ticker
                )
            )

            if not pd.notna(
                price
            ):
                raise ValueError(
                    "Live price is NaN."
                )

            if price <= 0:
                raise ValueError(
                    "Live price must "
                    "be greater than zero."
                )

            fetched_at = (
                current_time
                if current_time
                is not None
                else datetime.now()
                .astimezone()
            )

            return RoutedLivePrice(
                price=price,
                provider=provider.name,
                fetched_at=fetched_at,
            )

        except Exception as error:

            failures.append(
                f"{provider.name}: "
                f"{error}"
            )

    if not capable_provider_seen:
        raise LiveProviderRequiredError(
            "LIVE PRICE PROVIDER REQUIRED: "
            "No configured provider can "
            "supply a live price for "
            f"{ticker}."
        )

    failure_text = (
        " | ".join(
            failures
        )
        if failures
        else "No usable live price provider."
    )

    raise DataProviderError(
        "ALL LIVE PRICE PROVIDERS FAILED "
        f"for {ticker}: {failure_text}"
    )