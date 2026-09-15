from __future__ import annotations

from threading import RLock

from app.data.providers.angel_one import AngelOneProvider
from app.data.providers.angel_one_websocket import (
    AngelOneWebSocketProvider,
)
from app.data.providers.yahoo import YahooProvider


_PROVIDER_REGISTRY = {
    "YAHOO": YahooProvider,
    "ANGEL_ONE": AngelOneProvider,
}


_LIVE_PROVIDER_REGISTRY = {
    "ANGEL_ONE_WS": AngelOneWebSocketProvider,
}


_SHARED_LIVE_PROVIDERS = {}

_FACTORY_LOCK = RLock()


def _normalize_provider_name(
    provider_name: str,
) -> str:

    name = str(
        provider_name
    ).strip().upper()

    if not name:
        raise ValueError(
            "Provider name cannot be empty."
        )

    return name


def register_market_data_provider(
    provider_name: str,
    provider_class,
) -> None:

    name = _normalize_provider_name(
        provider_name
    )

    _PROVIDER_REGISTRY[
        name
    ] = provider_class


def register_live_quote_provider(
    provider_name: str,
    provider_class,
) -> None:

    name = _normalize_provider_name(
        provider_name
    )

    with _FACTORY_LOCK:

        _LIVE_PROVIDER_REGISTRY[
            name
        ] = provider_class

        old_instance = (
            _SHARED_LIVE_PROVIDERS.pop(
                name,
                None,
            )
        )

    if old_instance is not None:

        close_method = getattr(
            old_instance,
            "close",
            None,
        )

        if callable(close_method):
            close_method()


def get_market_data_provider(
    provider_name: str,
    **provider_kwargs,
):

    name = _normalize_provider_name(
        provider_name
    )

    provider_class = (
        _PROVIDER_REGISTRY.get(
            name
        )
    )

    if provider_class is None:
        raise ValueError(
            f"Unsupported market data provider: "
            f"{provider_name}. "
            f"Available providers: "
            f"{sorted(_PROVIDER_REGISTRY)}"
        )

    return provider_class(
        **provider_kwargs
    )


def get_live_quote_provider(
    provider_name: str = "ANGEL_ONE_WS",
    **provider_kwargs,
):

    name = _normalize_provider_name(
        provider_name
    )

    with _FACTORY_LOCK:

        provider_class = (
            _LIVE_PROVIDER_REGISTRY.get(
                name
            )
        )

        if provider_class is None:
            raise ValueError(
                "Unsupported live quote provider: "
                f"{provider_name}. "
                "Available providers: "
                f"{sorted(_LIVE_PROVIDER_REGISTRY)}"
            )

        existing = (
            _SHARED_LIVE_PROVIDERS.get(
                name
            )
        )

        if existing is not None:

            if provider_kwargs:
                raise ValueError(
                    "Cannot supply provider kwargs "
                    "after shared live provider "
                    "has already been created."
                )

            return existing

        provider = provider_class(
            **provider_kwargs
        )

        _SHARED_LIVE_PROVIDERS[
            name
        ] = provider

        return provider


def reset_live_quote_providers() -> None:
    """
    Close and remove shared live providers.

    Primarily useful for application shutdown
    and deterministic tests.
    """

    with _FACTORY_LOCK:

        providers = list(
            _SHARED_LIVE_PROVIDERS.values()
        )

        _SHARED_LIVE_PROVIDERS.clear()

    for provider in providers:

        close_method = getattr(
            provider,
            "close",
            None,
        )

        if callable(close_method):

            try:
                close_method()
            except Exception:
                pass