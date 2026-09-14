from __future__ import annotations

from datetime import datetime, timedelta
from math import isfinite
from typing import Any

import pandas as pd
import pyotp
from SmartApi import SmartConnect

from app.config.settings import AngelOneSettings
from app.data.providers.base import MarketDataProvider


_INTERVAL_MAP = {
    "1m": "ONE_MINUTE",
    "3m": "THREE_MINUTE",
    "5m": "FIVE_MINUTE",
    "10m": "TEN_MINUTE",
    "15m": "FIFTEEN_MINUTE",
    "30m": "THIRTY_MINUTE",
    "1h": "ONE_HOUR",
    "1d": "ONE_DAY",
}

_PERIOD_DAYS = {
    "1d": 1,
    "5d": 5,
    "1mo": 31,
    "3mo": 93,
    "6mo": 186,
    "1y": 366,
    "2y": 732,
    "5y": 1830,
}

_SUFFIX_TO_EXCHANGE = {
    ".NS": "NSE",
    ".BO": "BSE",
}


class AngelOneProvider(MarketDataProvider):
    """
    Read-only Angel One market-data provider.

    This class intentionally exposes no order-placement,
    modification, cancellation, GTT, position-conversion,
    or trading execution methods.
    """

    def __init__(
        self,
        settings: AngelOneSettings | None = None,
        client: Any | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        self._authenticated = client is not None
        self._symbol_cache: dict[tuple[str, str], tuple[str, str]] = {}

    @property
    def name(self) -> str:
        return "ANGEL_ONE"

    @property
    def supports_live_data(self) -> bool:
        return True

    @property
    def supports_live_price(self) -> bool:
        return True

    def _get_settings(self) -> AngelOneSettings:
        if self._settings is None:
            self._settings = AngelOneSettings.from_env()
        return self._settings

    def _ensure_authenticated(self) -> None:
        if self._authenticated and self._client is not None:
            return

        settings = self._get_settings()

        client = SmartConnect(api_key=settings.api_key)

        try:
            totp = pyotp.TOTP(settings.totp_secret).now()
        except Exception as exc:
            raise RuntimeError(
                "Unable to generate Angel One TOTP."
            ) from exc

        try:
            response = client.generateSession(
                settings.client_code,
                settings.mpin,
                totp,
            )
        except Exception as exc:
            raise RuntimeError(
                "Angel One authentication request failed."
            ) from exc

        if not isinstance(response, dict):
            raise RuntimeError(
                "Angel One returned an invalid authentication response."
            )

        if response.get("status") is not True:
            message = response.get("message") or "Unknown authentication error."
            raise RuntimeError(
                f"Angel One authentication failed: {message}"
            )

        self._client = client
        self._authenticated = True

    @staticmethod
    def _normalize_ticker(ticker: str) -> tuple[str, str]:
        ticker = str(ticker).strip().upper()

        if not ticker:
            raise ValueError("Ticker cannot be empty.")

        for suffix, exchange in _SUFFIX_TO_EXCHANGE.items():
            if ticker.endswith(suffix):
                symbol = ticker[: -len(suffix)]
                return exchange, symbol

        return "NSE", ticker

    def _resolve_symbol(self, ticker: str) -> tuple[str, str, str]:
        exchange, base_symbol = self._normalize_ticker(ticker)

        cache_key = (exchange, base_symbol)

        cached = self._symbol_cache.get(cache_key)
        if cached is not None:
            tradingsymbol, symboltoken = cached
            return exchange, tradingsymbol, symboltoken

        self._ensure_authenticated()

        try:
            response = self._client.searchScrip(exchange, base_symbol)
        except Exception as exc:
            raise RuntimeError(
                f"Angel One symbol search failed for {ticker}."
            ) from exc

        if not isinstance(response, dict) or response.get("status") is not True:
            message = (
                response.get("message")
                if isinstance(response, dict)
                else "Invalid response"
            )
            raise RuntimeError(
                f"Angel One symbol search failed for {ticker}: {message}"
            )

        results = response.get("data") or []

        if not results:
            raise ValueError(
                f"No Angel One instrument found for ticker {ticker}."
            )

        exact_candidates = []

        for item in results:
            item_exchange = str(item.get("exchange", "")).upper()
            tradingsymbol = str(item.get("tradingsymbol", "")).upper()

            if item_exchange != exchange:
                continue

            if tradingsymbol == base_symbol:
                exact_candidates.insert(0, item)
            elif tradingsymbol == f"{base_symbol}-EQ":
                exact_candidates.insert(0, item)
            elif tradingsymbol.startswith(base_symbol):
                exact_candidates.append(item)

        if not exact_candidates:
            raise ValueError(
                f"No unambiguous Angel One instrument found for {ticker}."
            )

        selected = exact_candidates[0]

        tradingsymbol = str(selected.get("tradingsymbol", "")).strip()
        symboltoken = str(selected.get("symboltoken", "")).strip()

        if not tradingsymbol or not symboltoken:
            raise RuntimeError(
                f"Angel One returned incomplete instrument data for {ticker}."
            )

        self._symbol_cache[cache_key] = (
            tradingsymbol,
            symboltoken,
        )

        return exchange, tradingsymbol, symboltoken

    @staticmethod
    def _period_to_days(period: str) -> int:
        period = str(period).strip().lower()

        if period not in _PERIOD_DAYS:
            raise ValueError(
                f"Unsupported Angel One period: {period}. "
                f"Supported: {sorted(_PERIOD_DAYS)}"
            )

        return _PERIOD_DAYS[period]

    @staticmethod
    def _interval_to_api(interval: str) -> str:
        interval = str(interval).strip().lower()

        if interval not in _INTERVAL_MAP:
            raise ValueError(
                f"Unsupported Angel One interval: {interval}. "
                f"Supported: {sorted(_INTERVAL_MAP)}"
            )

        return _INTERVAL_MAP[interval]

    def get_live_price(self, ticker: str) -> float:
        self._ensure_authenticated()

        exchange, tradingsymbol, symboltoken = self._resolve_symbol(ticker)

        try:
            response = self._client.ltpData(
                exchange,
                tradingsymbol,
                symboltoken,
            )
        except Exception as exc:
            raise RuntimeError(
                f"Angel One LTP request failed for {ticker}."
            ) from exc

        if not isinstance(response, dict) or response.get("status") is not True:
            message = (
                response.get("message")
                if isinstance(response, dict)
                else "Invalid response"
            )
            raise RuntimeError(
                f"Angel One LTP request failed for {ticker}: {message}"
            )

        data = response.get("data") or {}

        try:
            price = float(data["ltp"])
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError(
                f"Angel One returned invalid LTP data for {ticker}."
            ) from exc

        if not isfinite(price) or price <= 0:
            raise RuntimeError(
                f"Angel One returned invalid LTP value for {ticker}."
            )

        return price

    def get_ohlcv(
        self,
        ticker: str,
        period: str = "1y",
        interval: str = "1d",
    ) -> pd.DataFrame:
        self._ensure_authenticated()

        exchange, _, symboltoken = self._resolve_symbol(ticker)

        interval_api = self._interval_to_api(interval)
        days = self._period_to_days(period)

        now = datetime.now()
        start = now - timedelta(days=days)

        params = {
            "exchange": exchange,
            "symboltoken": symboltoken,
            "interval": interval_api,
            "fromdate": start.strftime("%Y-%m-%d %H:%M"),
            "todate": now.strftime("%Y-%m-%d %H:%M"),
        }

        try:
            response = self._client.getCandleData(params)
        except Exception as exc:
            raise RuntimeError(
                f"Angel One candle request failed for {ticker}."
            ) from exc

        if not isinstance(response, dict) or response.get("status") is not True:
            message = (
                response.get("message")
                if isinstance(response, dict)
                else "Invalid response"
            )
            raise RuntimeError(
                f"Angel One candle request failed for {ticker}: {message}"
            )

        rows = response.get("data") or []

        if not rows:
            raise RuntimeError(
                f"Angel One returned no candle data for {ticker}."
            )

        frame = pd.DataFrame(
            rows,
            columns=[
                "Datetime",
                "Open",
                "High",
                "Low",
                "Close",
                "Volume",
            ],
        )

        frame["Datetime"] = pd.to_datetime(
            frame["Datetime"],
            errors="coerce",
        )

        frame = frame.dropna(subset=["Datetime"])
        frame = frame.set_index("Datetime")

        for column in ["Open", "High", "Low", "Close", "Volume"]:
            frame[column] = pd.to_numeric(
                frame[column],
                errors="coerce",
            )

        frame = frame.dropna(
            subset=["Open", "High", "Low", "Close"]
        )

        frame = frame[~frame.index.duplicated(keep="last")]
        frame = frame.sort_index()

        if frame.empty:
            raise RuntimeError(
                f"Angel One returned unusable candle data for {ticker}."
            )

        return frame