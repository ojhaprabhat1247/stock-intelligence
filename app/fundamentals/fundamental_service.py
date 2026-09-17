from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.fundamentals.fundamental_engine import (
    analyze_fundamentals,
)
from app.fundamentals.providers.base import (
    FundamentalProviderError,
)
from app.fundamentals.providers.nse_official import (
    build_official_nse_provider,
)


@dataclass(frozen=True)
class FundamentalServiceResult:
    symbol: str
    status: str

    analysis: Any | None = None

    source: str | None = None
    source_timestamp: Any | None = None

    error: str | None = None


class FundamentalService:
    """
    Fetch + normalize + analyze real company fundamentals.

    Important:
    - failures never become positive fundamental evidence
    - results are cached for the current scan
    - one bad company must not crash the entire market scan
    """

    def __init__(
        self,
        provider=None,
    ) -> None:
        self._provider = (
            provider
            if provider is not None
            else build_official_nse_provider(
                max_filings=16,
            )
        )

        self._cache: dict[
            str,
            FundamentalServiceResult,
        ] = {}

    @staticmethod
    def _normalize_symbol(
        symbol: str,
    ) -> str:

        if not isinstance(
            symbol,
            str,
        ):
            raise ValueError(
                "symbol must be a string"
            )

        symbol = (
            symbol
            .strip()
            .upper()
        )

        if not symbol:
            raise ValueError(
                "symbol cannot be empty"
            )

        return symbol

    def get(
        self,
        symbol: str,
    ) -> FundamentalServiceResult:

        symbol = self._normalize_symbol(
            symbol
        )

        cached = self._cache.get(
            symbol
        )

        if cached is not None:
            return cached

        try:
            provider_result = (
                self._provider.get_history(
                    symbol
                )
            )

            history = (
                provider_result.history
            )

            analysis = (
                analyze_fundamentals(
                    history
                )
            )

            result = (
                FundamentalServiceResult(
                    symbol=symbol,

                    status="AVAILABLE",

                    analysis=analysis,

                    source=(
                        history.source
                    ),

                    source_timestamp=(
                        history.source_timestamp
                    ),

                    error=None,
                )
            )

        except FundamentalProviderError as error:

            result = (
                FundamentalServiceResult(
                    symbol=symbol,

                    status="UNAVAILABLE",

                    error=str(
                        error
                    ),
                )
            )

        except Exception as error:

            # Fail safely.
            # Unexpected parser/provider problems
            # must never generate fake positive
            # fundamental evidence.

            result = (
                FundamentalServiceResult(
                    symbol=symbol,

                    status="ERROR",

                    error=(
                        f"{type(error).__name__}: "
                        f"{error}"
                    ),
                )
            )

        self._cache[
            symbol
        ] = result

        return result

    def clear_cache(
        self,
    ) -> None:

        self._cache.clear()