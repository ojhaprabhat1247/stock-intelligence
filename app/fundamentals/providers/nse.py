from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from app.fundamentals.providers.base import (
    FundamentalDataProvider,
    FundamentalDataUnavailableError,
    FundamentalProviderMetadata,
    FundamentalProviderResult,
)
from app.fundamentals.providers.normalizer import (
    normalize_fundamental_payload,
)
from app.fundamentals.providers.schemas import RawFundamentalPayload


NSEPayloadFetcher = Callable[[str], RawFundamentalPayload]


class NSEFundamentalProvider(FundamentalDataProvider):
    """
    NSE fundamental-data provider.

    Transport/parsing is injected deliberately.

    This prevents the analysis layer from depending on undocumented NSE
    website endpoints and allows separate XBRL parsers for general companies,
    banks, NBFCs, insurers and other reporting schemas.
    """

    name = "NSE"

    def __init__(
        self,
        payload_fetcher: NSEPayloadFetcher | None = None,
    ) -> None:
        self._payload_fetcher = payload_fetcher

    def get_history(self, symbol: str) -> FundamentalProviderResult:
        normalized_symbol = self.normalize_symbol(symbol)

        if self._payload_fetcher is None:
            raise FundamentalDataUnavailableError(
                "NSE filing transport is not configured"
            )

        payload = self._payload_fetcher(normalized_symbol)

        if not isinstance(payload, RawFundamentalPayload):
            raise FundamentalDataUnavailableError(
                "NSE fetcher returned an invalid payload"
            )

        if payload.symbol.strip().upper() != normalized_symbol:
            raise FundamentalDataUnavailableError(
                "NSE payload symbol does not match requested symbol"
            )

        history = normalize_fundamental_payload(payload)

        metadata = FundamentalProviderMetadata(
            provider=self.name,
            symbol=normalized_symbol,
            fetched_at=datetime.now(timezone.utc),
            source_timestamp=history.source_timestamp,
            source_url=self._extract_source_url(payload.raw_data),
        )

        return FundamentalProviderResult(
            history=history,
            metadata=metadata,
            raw_data=payload.raw_data,
        )

    @staticmethod
    def _extract_source_url(
        raw_data: Any,
    ) -> str | None:
        if not isinstance(raw_data, dict):
            return None

        value = raw_data.get("source_url")

        if not isinstance(value, str):
            return None

        value = value.strip()

        return value or None