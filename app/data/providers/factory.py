from app.data.providers.base import (
    MarketDataProvider,
)
from app.data.providers.yahoo import (
    YahooProvider,
)


_PROVIDER_REGISTRY = {
    "YAHOO": YahooProvider,
}


def register_market_data_provider(
    provider_name: str,
    provider_class,
) -> None:

    if not isinstance(
        provider_name,
        str,
    ):
        raise ValueError(
            "Provider name must be a string."
        )

    name = (
        provider_name
        .strip()
        .upper()
    )

    if not name:
        raise ValueError(
            "Provider name cannot be empty."
        )

    if not isinstance(
        provider_class,
        type,
    ):
        raise ValueError(
            "Provider class must be a class."
        )

    if not issubclass(
        provider_class,
        MarketDataProvider,
    ):
        raise ValueError(
            "Provider class must inherit "
            "MarketDataProvider."
        )

    _PROVIDER_REGISTRY[
        name
    ] = provider_class


def get_market_data_provider(
    provider_name: str,
) -> MarketDataProvider:

    if not isinstance(
        provider_name,
        str,
    ):
        raise ValueError(
            "Provider name must be a string."
        )

    provider_name = (
        provider_name
        .strip()
        .upper()
    )

    if not provider_name:
        raise ValueError(
            "Provider name cannot be empty."
        )

    provider_class = (
        _PROVIDER_REGISTRY.get(
            provider_name
        )
    )

    if provider_class is None:
        raise ValueError(
            "Unsupported market data provider: "
            f"{provider_name}"
        )

    return provider_class()