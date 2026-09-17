from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterator
from urllib.parse import urljoin

import requests

from app.fundamentals.providers.base import (
    FundamentalDataUnavailableError,
)


@dataclass(frozen=True)
class NSEFilingRecord:
    symbol: str
    xbrl_url: str
    raw: dict[str, Any]


class NSEIntegratedFilingTransport:
    API_URL = "https://www.nseindia.com/api/integrated-filing-results"

    PAGE_URL = (
        "https://www.nseindia.com/"
        "companies-listing/corporate-integrated-filing"
    )

    ARCHIVE_BASE = "https://nsearchives.nseindia.com/"

    def __init__(
        self,
        session: requests.Session | None = None,
        timeout: float = 12.0,
    ) -> None:
        self.session = session or requests.Session()
        self.timeout = timeout
        self._bootstrapped = False

        self.session.headers.update(
            {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/152.0 Safari/537.36"
                ),
                "Accept": "application/json,text/plain,*/*",
                "Accept-Language": "en-US,en;q=0.9",
                "Referer": self.PAGE_URL,
                "X-Requested-With": "XMLHttpRequest",
                "Cache-Control": "no-cache",
                "Pragma": "no-cache",
            }
        )

    def _bootstrap(self) -> None:
        if self._bootstrapped:
            return

        try:
            response = self.session.get(
                self.PAGE_URL,
                timeout=self.timeout,
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            raise FundamentalDataUnavailableError(
                f"NSE bootstrap failed: {exc}"
            ) from exc

        self._bootstrapped = True

    def _request_json(
        self,
        params: dict[str, Any],
    ) -> Any:
        self._bootstrap()

        for attempt in range(2):
            try:
                response = self.session.get(
                    self.API_URL,
                    params=params,
                    timeout=self.timeout,
                )

                if response.status_code in {401, 403} and attempt == 0:
                    self._bootstrapped = False
                    self._bootstrap()
                    continue

                response.raise_for_status()
                return response.json()

            except (requests.RequestException, ValueError) as exc:
                if attempt == 1:
                    raise FundamentalDataUnavailableError(
                        f"NSE filing API failed: {exc}"
                    ) from exc

        raise FundamentalDataUnavailableError(
            "NSE filing API failed without response"
        )

    @staticmethod
    def _walk_dicts(value: Any) -> Iterator[dict[str, Any]]:
        if isinstance(value, dict):
            yield value

            for child in value.values():
                yield from NSEIntegratedFilingTransport._walk_dicts(
                    child
                )

        elif isinstance(value, list):
            for child in value:
                yield from NSEIntegratedFilingTransport._walk_dicts(
                    child
                )

    @staticmethod
    def _canonical_key(value: str) -> str:
        return "".join(
            ch.lower()
            for ch in value
            if ch.isalnum()
        )

    @classmethod
    def _record_symbol(
        cls,
        record: dict[str, Any],
    ) -> str | None:
        for key, value in record.items():
            if not isinstance(value, str):
                continue

            key_norm = cls._canonical_key(str(key))

            if "symbol" in key_norm:
                candidate = value.strip().upper()

                if candidate:
                    return candidate

        return None

    @classmethod
    def _normalize_url(
        cls,
        value: str,
    ) -> str | None:
        candidate = value.strip()

        if not candidate:
            return None

        lower = candidate.lower()

        if (
            "xbrl" not in lower
            and "ixbrl" not in lower
        ):
            return None

        if not (
            ".html" in lower
            or ".htm" in lower
        ):
            return None

        if candidate.startswith("//"):
            return "https:" + candidate

        if candidate.startswith("http://") or candidate.startswith(
            "https://"
        ):
            return candidate

        if candidate.startswith("nsearchives."):
            return "https://" + candidate

        if candidate.startswith("/"):
            if "corporate" in lower:
                return urljoin(cls.ARCHIVE_BASE, candidate)

            return urljoin(
                "https://www.nseindia.com",
                candidate,
            )

        if "corporate/" in lower:
            return urljoin(cls.ARCHIVE_BASE, candidate)

        return None

    @classmethod
    def _extract_xbrl_url(
        cls,
        record: dict[str, Any],
    ) -> str | None:
        preferred: list[str] = []
        fallback: list[str] = []

        for key, value in record.items():
            if not isinstance(value, str):
                continue

            url = cls._normalize_url(value)

            if url is None:
                continue

            key_norm = cls._canonical_key(str(key))

            if "xbrl" in key_norm:
                preferred.append(url)
            else:
                fallback.append(url)

        if preferred:
            return preferred[0]

        if fallback:
            return fallback[0]

        return None

    def list_financial_filings(
        self,
        symbol: str,
        *,
        size: int = 50,
    ) -> list[NSEFilingRecord]:
        symbol = symbol.strip().upper()

        if not symbol:
            raise ValueError("symbol cannot be empty")

        payload = self._request_json(
            {
                "type": "Integrated Filing- Financials",
                "index": "equities",
                "symbol": symbol,
                "period_ended": "all",
                "page": 1,
                "size": size,
            }
        )

        records: list[NSEFilingRecord] = []
        seen_urls: set[str] = set()

        for record in self._walk_dicts(payload):
            record_symbol = self._record_symbol(record)

            if (
                record_symbol is not None
                and record_symbol != symbol
            ):
                continue

            url = self._extract_xbrl_url(record)

            if not url or url in seen_urls:
                continue

            seen_urls.add(url)

            records.append(
                NSEFilingRecord(
                    symbol=record_symbol or symbol,
                    xbrl_url=url,
                    raw=record,
                )
            )

        if not records:
            raise FundamentalDataUnavailableError(
                f"No NSE Integrated Financial XBRL filings found "
                f"for {symbol}"
            )

        return records

    def fetch_xbrl_html(
        self,
        url: str,
    ) -> str:
        if not isinstance(url, str) or not url.startswith(
            ("https://", "http://")
        ):
            raise ValueError("valid XBRL URL required")

        try:
            response = self.session.get(
                url,
                timeout=self.timeout,
                headers={
                    "Referer": self.PAGE_URL,
                    "Accept": "text/html,*/*",
                },
            )
            response.raise_for_status()

        except requests.RequestException as exc:
            raise FundamentalDataUnavailableError(
                f"NSE XBRL download failed: {exc}"
            ) from exc

        text = response.text

        if not text or len(text.strip()) < 100:
            raise FundamentalDataUnavailableError(
                "NSE XBRL response is empty or incomplete"
            )

        return text