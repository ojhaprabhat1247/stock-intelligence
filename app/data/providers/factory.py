from __future__ import annotations

from app.data.providers.angel_one import AngelOneProvider
from app.data.providers.yahoo import YahooProvider


_PROVIDER_REGISTRY = {
    "YAHOO": YahooProvider,
    "ANGEL_ONE": AngelOneProvider,
}


def register_market_data_provider(
    provider_name: str,
    provider_class,
) -> None:
    name = str(provider_name).strip().upper()

    if not name:
        raise ValueError("Provider name cannot be empty.")

    _PROVIDER_REGISTRY[name] = provider_class


def get_market_data_provider(
    provider_name: str,
    **provider_kwargs,
):
    name = str(provider_name).strip().upper()

    if not name:
        raise ValueError("Provider name cannot be empty.")

    provider_class = _PROVIDER_REGISTRY.get(name)

    if provider_class is None:
        raise ValueError(
            f"Unsupported market data provider: {provider_name}. "
            f"Available providers: {sorted(_PROVIDER_REGISTRY)}"
        )

    return provider_class(**provider_kwargs)