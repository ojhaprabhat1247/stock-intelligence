from __future__ import annotations

import time
from datetime import datetime, timedelta
from math import isfinite
from typing import Any, Callable
from zoneinfo import ZoneInfo

import pandas as pd
import pyotp

# Importing SmartApi performs third-party environment discovery in some
# versions.  Keep the symbol patchable for existing injected-client tests, but
# defer importing the package until a caller explicitly authenticates.
SmartConnect = None

from app.config.settings import AngelOneSettings
from app.data.providers.base import MarketDataProvider

from app.data.providers.angel_instrument_master import (
    AngelInstrumentMaster,
    AngelInstrumentMasterError,
)

IST = ZoneInfo("Asia/Kolkata")


def _smart_connect_factory():
    global SmartConnect
    if SmartConnect is None:
        from SmartApi import SmartConnect as smart_connect
        SmartConnect = smart_connect
    return SmartConnect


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


# Canonical Yahoo-style index tickers used by the analysis layer mapped to
# Angel One SmartAPI spot-index instruments.
#
# These tokens/names are from Angel One's published SmartAPI index list.
# Keeping this registry centralized prevents sector indices from falling
# through to searchScrip(), which is intended for searchable scrips and
# rejected these Yahoo-style aliases during real validation.
_ANGEL_INDEX_MAPPINGS: dict[str, tuple[str, str, str]] = {
    "^NSEI": ("NSE", "Nifty 50", "99926000"),
    "^NSEBANK": ("NSE", "Nifty Bank", "99926009"),
    "^CNXIT": ("NSE", "Nifty IT", "99926008"),
    "^CNXENERGY": ("NSE", "Nifty Energy", "99926020"),
    "^CNXFMCG": ("NSE", "Nifty FMCG", "99926021"),
    "^CNXPHARMA": ("NSE", "Nifty Pharma", "99926023"),
    "^CNXAUTO": ("NSE", "Nifty Auto", "99926029"),
    "^CNXMETAL": ("NSE", "Nifty Metal", "99926030"),
}


# Conservative request windows.
# These are our own safety/configuration limits,
# not claims about Angel One's official maximum API limits.
_DEFAULT_CHUNK_DAYS = {
    "1m": 20,
    "3m": 30,
    "5m": 30,
    "10m": 45,
    "15m": 60,
    "30m": 90,
    "1h": 180,
    "1d": 365,
}


class AngelOneProvider(MarketDataProvider):
    """
    Read-only Angel One market-data provider.

    Intentionally exposes NO:
    - placeOrder
    - modifyOrder
    - cancelOrder
    - GTT
    - position conversion
    - trade execution
    """

    def timestamp_convention(self, interval: str) -> str:
        return "SESSION_DATE" if interval == "1d" else "START"

    def __init__(
        self,
        settings: AngelOneSettings | None = None,
        client: Any | None = None,
        *,
        instrument_master: AngelInstrumentMaster | None = None,
        max_retries: int = 3,
        retry_backoff_seconds: float = 0.5,
        chunk_pause_seconds: float = 0.10,
        sleep_fn: Callable[[float], None] = time.sleep,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        if max_retries < 1:
            raise ValueError(
                "max_retries must be at least 1."
            )

        if retry_backoff_seconds < 0:
            raise ValueError(
                "retry_backoff_seconds cannot be negative."
            )

        if chunk_pause_seconds < 0:
            raise ValueError(
                "chunk_pause_seconds cannot be negative."
            )

        self._settings = settings
        self._client = client

        # A caller-supplied client may already be usable for REST
        # tests/calls, but it does not prove that we possess
        # WebSocket credentials.
        self._authenticated = client is not None

        self._jwt_token: str | None = None
        self._feed_token: str | None = None
        self._refresh_token: str | None = None

        self._max_retries = max_retries
        self._retry_backoff_seconds = retry_backoff_seconds
        self._chunk_pause_seconds = chunk_pause_seconds

        self._sleep = sleep_fn
        self._now_fn = now_fn or (
            lambda: datetime.now(IST)
        )

        # Production provider:
        # use the official Angel instrument master.
        #
        # Injected client:
        # preserve deterministic/unit-test behaviour and do not
        # accidentally perform a real instrument-master download.
        #
        # Tests that specifically exercise instrument-master
        # integration can explicitly inject instrument_master.
        if instrument_master is not None:
            self._instrument_master = instrument_master

        elif client is None:
            self._instrument_master = AngelInstrumentMaster()

        else:
            self._instrument_master = None

        self._symbol_cache: dict[
            tuple[str, str],
            tuple[str, str],
        ] = {}

    @property
    def name(self) -> str:
        return "ANGEL_ONE"

    @property
    def supports_live_data(self) -> bool:
        return True

    @property
    def supports_live_price(self) -> bool:
        return True
    
    @property
    def supports_verified_live_quote(self) -> bool:
        """
        Angel One REST ltpData() currently returns LTP
        without an exchange/feed timestamp in our verified
        response.

        Therefore this REST provider must NOT be trusted
        for freshness-critical live recommendations.
        """
        return False

    def _get_settings(self) -> AngelOneSettings:
        if self._settings is None:
            self._settings = AngelOneSettings.from_env()

        return self._settings

    def _ensure_authenticated(self) -> None:
        if self._authenticated and self._client is not None:
            return

        settings = self._get_settings()

        try:
            totp = pyotp.TOTP(
                settings.totp_secret
            ).now()
        except Exception as exc:
            raise RuntimeError(
                "Unable to generate Angel One TOTP."
            ) from exc

        try:
            client = _smart_connect_factory()(
                api_key=settings.api_key
            )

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
                "Angel One returned invalid authentication response."
            )

        if response.get("status") is not True:
            message = (
                response.get("message")
                or "Unknown authentication error."
            )

            raise RuntimeError(
                f"Angel One authentication failed: {message}"
            )

        data = response.get("data")

        if not isinstance(data, dict):
            raise RuntimeError(
                "Angel One authentication response "
                "does not contain valid session data."
            )

        jwt_token = str(
            data.get("jwtToken") or ""
        ).strip()

        feed_token = str(
            data.get("feedToken") or ""
        ).strip()

        refresh_token = str(
            data.get("refreshToken") or ""
        ).strip()

        if not jwt_token:
            raise RuntimeError(
                "Angel One authentication response "
                "does not contain JWT token."
            )

        if not feed_token:
            raise RuntimeError(
                "Angel One authentication response "
                "does not contain feed token."
            )

        # Commit authentication state only after the complete
        # response has passed validation.
        self._client = client
        self._jwt_token = jwt_token
        self._feed_token = feed_token
        self._refresh_token = (
            refresh_token or None
        )
        self._authenticated = True

    def get_websocket_credentials(
        self,
    ) -> tuple[str, str]:
        """
        Return credentials from the existing authenticated session.

        This method MUST NOT create a second Angel One session.
        """

        self._ensure_authenticated()

        jwt_token = str(
            self._jwt_token or ""
        ).strip()

        feed_token = str(
            self._feed_token or ""
        ).strip()

        if not jwt_token or not feed_token:
            raise RuntimeError(
                "Angel One WebSocket credentials are unavailable "
                "from the current authenticated session."
            )

        return jwt_token, feed_token

    @staticmethod
    def _normalize_ticker(
        ticker: str,
    ) -> tuple[str, str]:

        ticker = str(ticker).strip().upper()

        if not ticker:
            raise ValueError(
                "Ticker cannot be empty."
            )

        for suffix, exchange in (
            _SUFFIX_TO_EXCHANGE.items()
        ):
            if ticker.endswith(suffix):
                return (
                    exchange,
                    ticker[: -len(suffix)],
                )

        return "NSE", ticker

    def _call_with_retry(
        self,
        operation_name: str,
        function: Callable,
        *args,
        **kwargs,
    ):
        last_error = None

        for attempt in range(
            1,
            self._max_retries + 1,
        ):
            try:
                return function(
                    *args,
                    **kwargs,
                )

            except Exception as exc:
                last_error = exc

                if attempt >= self._max_retries:
                    break

                delay = (
                    self._retry_backoff_seconds
                    * (2 ** (attempt - 1))
                )

                self._sleep(delay)

        raise RuntimeError(
            f"Angel One {operation_name} failed "
            f"after {self._max_retries} attempts."
        ) from last_error

    def _resolve_symbol(
        self,
        ticker: str,
    ) -> tuple[str, str, str]:

        normalized_ticker = str(
            ticker
        ).strip().upper()

        if not normalized_ticker:
            raise ValueError(
                "Ticker cannot be empty."
            )

        # =================================================
        # 1. Static index aliases
        # =================================================

        mapped_index = _ANGEL_INDEX_MAPPINGS.get(
            normalized_ticker
        )

        if mapped_index is not None:
            return mapped_index

        # =================================================
        # 2. Normalize ticker
        # =================================================

        exchange, base_symbol = self._normalize_ticker(
            ticker
        )

        cache_key = (
            exchange,
            base_symbol,
        )

        # =================================================
        # 3. Existing symbol cache
        # =================================================

        cached = self._symbol_cache.get(
            cache_key
        )

        if cached is not None:
            tradingsymbol, symboltoken = cached

            return (
                exchange,
                tradingsymbol,
                symboltoken,
            )

        # Keep the original master failure so a final
        # fail-closed error can retain useful context.
        instrument_master_error: Exception | None = None

        # =================================================
        # 4. Official Angel Instrument Master
        #
        # Production uses this deterministic resolver first.
        #
        # If a client was injected without an explicitly
        # injected instrument master, this block is skipped.
        # That keeps FakeAngelClient tests isolated from the
        # real network.
        # =================================================

        if self._instrument_master is not None:
            try:
                instrument = (
                    self._instrument_master.resolve_cash_equity(
                        exchange,
                        base_symbol,
                    )
                )

            except (
                AngelInstrumentMasterError,
                ValueError,
            ) as exc:
                instrument_master_error = exc

            else:
                tradingsymbol = str(
                    instrument.tradingsymbol
                ).strip()

                symboltoken = str(
                    instrument.symboltoken
                ).strip()

                if not tradingsymbol or not symboltoken:
                    raise ValueError(
                        f"Unable to resolve {ticker} "
                        f"to one unambiguous "
                        f"cash-equity instrument."
                    )

                self._symbol_cache[
                    cache_key
                ] = (
                    tradingsymbol,
                    symboltoken,
                )

                return (
                    exchange,
                    tradingsymbol,
                    symboltoken,
                )

        # =================================================
        # 5. Controlled SmartAPI searchScrip fallback
        # =================================================

        self._ensure_authenticated()

        eq_symbol = (
            f"{base_symbol}-EQ"
        )

        def search(
            search_text: str,
        ) -> list[dict]:

            response = self._call_with_retry(
                "symbol search",
                self._client.searchScrip,
                exchange,
                search_text,
            )

            if not isinstance(
                response,
                dict,
            ):
                return []

            if response.get(
                "status"
            ) is not True:
                return []

            results = (
                response.get(
                    "data"
                )
                or []
            )

            if not isinstance(
                results,
                list,
            ):
                return []

            valid_items: list[dict] = []

            for item in results:
                if not isinstance(
                    item,
                    dict,
                ):
                    continue

                item_exchange = str(
                    item.get(
                        "exchange",
                        "",
                    )
                ).strip().upper()

                tradingsymbol = str(
                    item.get(
                        "tradingsymbol",
                        "",
                    )
                ).strip().upper()

                symboltoken = str(
                    item.get(
                        "symboltoken",
                        "",
                    )
                ).strip()

                if (
                    item_exchange == exchange
                    and tradingsymbol
                    and symboltoken
                ):
                    valid_items.append(
                        item
                    )

            return valid_items

        def exact_candidates(
            items: list[dict],
        ) -> tuple[
            list[dict],
            list[dict],
        ]:

            exact_eq = [
                item
                for item in items
                if str(
                    item.get(
                        "tradingsymbol",
                        "",
                    )
                ).strip().upper()
                == eq_symbol
            ]

            exact_plain = [
                item
                for item in items
                if str(
                    item.get(
                        "tradingsymbol",
                        "",
                    )
                ).strip().upper()
                == base_symbol
            ]

            return (
                exact_eq,
                exact_plain,
            )

        # =================================================
        # 6. First controlled SmartAPI search
        # =================================================

        valid_items = search(
            base_symbol
        )

        exact_eq, exact_plain = (
            exact_candidates(
                valid_items
            )
        )

        # =================================================
        # 7. NSE -EQ controlled fallback
        #
        # Only retry with -EQ when the first search returned
        # no usable instruments at all.
        # =================================================

        if (
            len(exact_eq) != 1
            and len(exact_plain) != 1
            and exchange == "NSE"
            and not valid_items
        ):
            fallback_items = search(
                eq_symbol
            )

            valid_items.extend(
                fallback_items
            )

            exact_eq, exact_plain = (
                exact_candidates(
                    valid_items
                )
            )

        # =================================================
        # 8. Exact SmartAPI selection
        # =================================================

        selected = None

        if len(exact_eq) == 1:
            selected = exact_eq[0]

        elif len(exact_plain) == 1:
            selected = exact_plain[0]

        # Multiple/ambiguous/non-exact results must never be
        # guessed.
        if selected is None:
            raise ValueError(
                f"Unable to resolve {ticker} "
                f"to one unambiguous "
                f"cash-equity instrument."
            ) from instrument_master_error

        tradingsymbol = str(
            selected[
                "tradingsymbol"
            ]
        ).strip()

        symboltoken = str(
            selected[
                "symboltoken"
            ]
        ).strip()

        if not tradingsymbol or not symboltoken:
            raise ValueError(
                f"Unable to resolve {ticker} "
                f"to one unambiguous "
                f"cash-equity instrument."
            )

        # =================================================
        # 9. Cache successful resolution
        # =================================================

        self._symbol_cache[
            cache_key
        ] = (
            tradingsymbol,
            symboltoken,
        )

        return (
            exchange,
            tradingsymbol,
            symboltoken,
        )

    @staticmethod
    def _period_to_days(
        period: str,
    ) -> int:

        period = str(period).strip().lower()

        if period not in _PERIOD_DAYS:
            raise ValueError(
                f"Unsupported Angel One period: "
                f"{period}. Supported: "
                f"{sorted(_PERIOD_DAYS)}"
            )

        return _PERIOD_DAYS[period]

    @staticmethod
    def _interval_to_api(
        interval: str,
    ) -> str:

        interval = str(interval).strip().lower()

        if interval not in _INTERVAL_MAP:
            raise ValueError(
                f"Unsupported Angel One interval: "
                f"{interval}. Supported: "
                f"{sorted(_INTERVAL_MAP)}"
            )

        return _INTERVAL_MAP[interval]

    @staticmethod
    def _build_chunks(
        start: datetime,
        end: datetime,
        chunk_days: int,
    ) -> list[tuple[datetime, datetime]]:

        if start >= end:
            raise ValueError(
                "Historical start must be before end."
            )

        if chunk_days < 1:
            raise ValueError(
                "chunk_days must be positive."
            )

        chunks = []

        cursor = start

        while cursor < end:
            chunk_end = min(
                cursor + timedelta(
                    days=chunk_days
                ),
                end,
            )

            chunks.append(
                (
                    cursor,
                    chunk_end,
                )
            )

            cursor = chunk_end

        return chunks

    @staticmethod
    def _parse_candles(
        rows: list,
        ticker: str,
    ) -> pd.DataFrame:

        if not rows:
            return pd.DataFrame(
                columns=[
                    "Open",
                    "High",
                    "Low",
                    "Close",
                    "Volume",
                ]
            )

        valid_rows = [
            row
            for row in rows
            if isinstance(row, (list, tuple))
            and len(row) >= 6
        ]

        if not valid_rows:
            raise RuntimeError(
                f"Angel One returned malformed "
                f"candle data for {ticker}."
            )

        frame = pd.DataFrame(
            [
                row[:6]
                for row in valid_rows
            ],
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

        frame = frame.dropna(
            subset=["Datetime"]
        )

        for column in (
            "Open",
            "High",
            "Low",
            "Close",
            "Volume",
        ):
            frame[column] = pd.to_numeric(
                frame[column],
                errors="coerce",
            )

        frame = frame.dropna(
            subset=[
                "Open",
                "High",
                "Low",
                "Close",
            ]
        )

        frame = frame[
            (frame["Open"] > 0)
            & (frame["High"] > 0)
            & (frame["Low"] > 0)
            & (frame["Close"] > 0)
            & (frame["Volume"].fillna(0) >= 0)
            & (
                frame["High"]
                >= frame[
                    [
                        "Open",
                        "Close",
                    ]
                ].max(axis=1)
            )
            & (
                frame["Low"]
                <= frame[
                    [
                        "Open",
                        "Close",
                    ]
                ].min(axis=1)
            )
            & (
                frame["High"]
                >= frame["Low"]
            )
        ]

        frame = frame.set_index(
            "Datetime"
        )

        frame = frame[
            ~frame.index.duplicated(
                keep="last"
            )
        ]

        frame = frame.sort_index()

        return frame

    def get_live_price(
        self,
        ticker: str,
    ) -> float:

        self._ensure_authenticated()

        (
            exchange,
            tradingsymbol,
            symboltoken,
        ) = self._resolve_symbol(ticker)

        response = self._call_with_retry(
            "LTP request",
            self._client.ltpData,
            exchange,
            tradingsymbol,
            symboltoken,
        )

        if (
            not isinstance(response, dict)
            or response.get("status") is not True
        ):
            message = (
                response.get("message")
                if isinstance(response, dict)
                else "Invalid response"
            )

            raise RuntimeError(
                f"Angel One LTP request failed "
                f"for {ticker}: {message}"
            )

        data = response.get("data") or {}

        try:
            price = float(data["ltp"])
        except (
            KeyError,
            TypeError,
            ValueError,
        ) as exc:
            raise RuntimeError(
                f"Angel One returned invalid "
                f"LTP data for {ticker}."
            ) from exc

        if (
            not isfinite(price)
            or price <= 0
        ):
            raise RuntimeError(
                f"Angel One returned invalid "
                f"LTP value for {ticker}."
            )

        return price

    def get_ohlcv(
        self,
        ticker: str,
        period: str = "1y",
        interval: str = "1d",
    ) -> pd.DataFrame:

        self._ensure_authenticated()

        (
            exchange,
            _tradingsymbol,
            symboltoken,
        ) = self._resolve_symbol(ticker)

        normalized_interval = (
            str(interval)
            .strip()
            .lower()
        )

        interval_api = (
            self._interval_to_api(
                normalized_interval
            )
        )

        days = self._period_to_days(
            period
        )

        end = self._now_fn()

        if end.tzinfo is None:
            end = end.replace(
                tzinfo=IST
            )
        else:
            end = end.astimezone(
                IST
            )

        start = end - timedelta(
            days=days
        )

        chunk_days = (
            _DEFAULT_CHUNK_DAYS[
                normalized_interval
            ]
        )

        chunks = self._build_chunks(
            start,
            end,
            chunk_days,
        )

        frames = []

        for index, (
            chunk_start,
            chunk_end,
        ) in enumerate(chunks):

            params = {
                "exchange": exchange,
                "symboltoken": symboltoken,
                "interval": interval_api,
                "fromdate": (
                    chunk_start.strftime(
                        "%Y-%m-%d %H:%M"
                    )
                ),
                "todate": (
                    chunk_end.strftime(
                        "%Y-%m-%d %H:%M"
                    )
                ),
            }

            response = self._call_with_retry(
                "historical candle request",
                self._client.getCandleData,
                params,
            )

            if (
                not isinstance(response, dict)
                or response.get("status")
                is not True
            ):
                message = (
                    response.get("message")
                    if isinstance(
                        response,
                        dict,
                    )
                    else "Invalid response"
                )

                raise RuntimeError(
                    f"Angel One candle request "
                    f"failed for {ticker}: "
                    f"{message}"
                )

            frame = self._parse_candles(
                response.get("data")
                or [],
                ticker,
            )

            if not frame.empty:
                frames.append(frame)

            if (
                index < len(chunks) - 1
                and self._chunk_pause_seconds
                > 0
            ):
                self._sleep(
                    self._chunk_pause_seconds
                )

        if not frames:
            raise RuntimeError(
                f"Angel One returned no usable "
                f"candle data for {ticker}."
            )

        result = pd.concat(
            frames,
            axis=0,
        )

        result = result[
            ~result.index.duplicated(
                keep="last"
            )
        ]

        result = result.sort_index()

        if result.empty:
            raise RuntimeError(
                f"Angel One returned unusable "
                f"candle data for {ticker}."
            )

        return result[
            [
                "Open",
                "High",
                "Low",
                "Close",
                "Volume",
            ]
        ]
