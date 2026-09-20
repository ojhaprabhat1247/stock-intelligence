from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from copy import deepcopy
from threading import Lock
from typing import Any

import requests


ANGEL_INSTRUMENT_MASTER_URL = (
    "https://margincalculator.angelone.in/"
    "OpenAPI_File/files/OpenAPIScripMaster.json"
)


class AngelInstrumentMasterError(RuntimeError):
    pass


@dataclass(frozen=True)
class AngelInstrument:
    exchange: str
    tradingsymbol: str
    symboltoken: str
    name: str


class AngelInstrumentMaster:
    def __init__(
        self,
        session: requests.Session | None = None,
        timeout: float = 15.0,
        cache_ttl: timedelta = timedelta(hours=12),
    ) -> None:
        self._session = session or requests.Session()
        self._timeout = timeout
        self._cache_ttl = cache_ttl

        self._items: list[dict[str, Any]] | None = None
        self._fetched_at: datetime | None = None
        self._lock = Lock()

    def _cache_valid(self) -> bool:
        if self._items is None or self._fetched_at is None:
            return False

        return (
            datetime.utcnow() - self._fetched_at
            <= self._cache_ttl
        )

    def _download(self) -> list[dict[str, Any]]:
        try:
            response = self._session.get(
                ANGEL_INSTRUMENT_MASTER_URL,
                timeout=self._timeout,
            )
            response.raise_for_status()

            payload = response.json()

        except Exception as exc:
            raise AngelInstrumentMasterError(
                f"Angel instrument master download failed: {exc}"
            ) from exc

        if not isinstance(payload, list):
            raise AngelInstrumentMasterError(
                "Angel instrument master returned invalid payload"
            )

        items = [
            item
            for item in payload
            if isinstance(item, dict)
        ]

        if not items:
            raise AngelInstrumentMasterError(
                "Angel instrument master returned no instruments"
            )

        return items

    def _get_items(self) -> list[dict[str, Any]]:
        with self._lock:
            if self._cache_valid():
                return self._items or []

            items = self._download()

            self._items = items
            self._fetched_at = datetime.utcnow()

            return items

    def snapshot(self) -> tuple[list[dict[str, Any]], datetime]:
        """Copy the current cached master with its actual retrieval time.

        This is a current snapshot, not historical membership or exchange
        publication time. Reuses the resolver's lock, TTL and download path.
        """
        self._get_items()
        with self._lock:
            return deepcopy(self._items), self._fetched_at.replace(tzinfo=timezone.utc)

    @staticmethod
    def _exchange_segment(exchange: str) -> str:
        exchange = exchange.strip().upper()

        mapping = {
            "NSE": "NSE",
            "BSE": "BSE",
        }

        if exchange not in mapping:
            raise ValueError(
                f"Unsupported exchange: {exchange}"
            )

        return mapping[exchange]

    def resolve_cash_equity(
        self,
        exchange: str,
        base_symbol: str,
    ) -> AngelInstrument:

        exchange = exchange.strip().upper()
        base_symbol = base_symbol.strip().upper()

        if not base_symbol:
            raise ValueError(
                "base_symbol cannot be empty"
            )

        target_symbol = (
            f"{base_symbol}-EQ"
            if exchange == "NSE"
            else base_symbol
        )

        items = self._get_items()

        candidates: list[AngelInstrument] = []

        for item in items:
            exch_seg = str(
                item.get("exch_seg", "")
            ).strip().upper()

            tradingsymbol = str(
                item.get("symbol", "")
            ).strip().upper()

            name = str(
                item.get("name", "")
            ).strip().upper()

            token = str(
                item.get("token", "")
            ).strip()

            if exch_seg != exchange:
                continue

            if tradingsymbol != target_symbol:
                continue

            if not token:
                continue

            if name and name != base_symbol:
                continue

            candidates.append(
                AngelInstrument(
                    exchange=exchange,
                    tradingsymbol=tradingsymbol,
                    symboltoken=token,
                    name=name or base_symbol,
                )
            )

        if len(candidates) != 1:
            raise AngelInstrumentMasterError(
                f"Unable to resolve {exchange}:{base_symbol} "
                f"to one unique cash-equity instrument"
            )

        return candidates[0]
