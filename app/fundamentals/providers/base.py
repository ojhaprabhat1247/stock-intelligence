from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from app.fundamentals.models import FundamentalHistory


class FundamentalProviderError(RuntimeError):
    """Base exception for fundamental-data provider failures."""


class FundamentalDataUnavailableError(FundamentalProviderError):
    """Raised when reliable fundamental data is unavailable for a symbol."""


class FundamentalDataStaleError(FundamentalProviderError):
    """Raised when provider data is too stale for the requested analysis."""


class FundamentalDataValidationError(FundamentalProviderError):
    """Raised when provider data fails structural or financial validation."""


@dataclass(frozen=True)
class FundamentalProviderMetadata:
    provider: str
    symbol: str
    fetched_at: datetime
    source_timestamp: datetime | None = None
    source_url: str | None = None


@dataclass(frozen=True)
class FundamentalProviderResult:
    history: FundamentalHistory
    metadata: FundamentalProviderMetadata
    raw_data: Mapping[str, Any] | None = None


class FundamentalDataProvider(ABC):
    """
    Common interface for all fundamental-data providers.

    Every provider must return normalized FundamentalHistory data so the
    analysis engine never needs to understand provider-specific schemas.
    """

    name: str

    @abstractmethod
    def get_history(self, symbol: str) -> FundamentalProviderResult:
        """
        Fetch and normalize annual + quarterly fundamental history.

        Implementations must:
        - validate the symbol
        - preserve missing values instead of converting them to zero
        - preserve source/provenance information
        - raise FundamentalProviderError subclasses on provider failures
        - return periods ordered oldest -> newest
        """
        raise NotImplementedError

    @staticmethod
    def normalize_symbol(symbol: str) -> str:
        if not isinstance(symbol, str):
            raise ValueError("symbol must be a string")

        normalized = symbol.strip().upper()

        if not normalized:
            raise ValueError("symbol cannot be empty")

        return normalized

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(name={self.name!r})"