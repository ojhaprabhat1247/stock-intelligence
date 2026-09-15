from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from math import isfinite
from typing import Any, Callable

import pyotp
from SmartApi.smartWebSocketV2 import SmartWebSocketV2

from app.data.live_quote import IST, LiveQuote, validate_live_quote
from app.data.providers.angel_one import AngelOneProvider


class AngelOneWebSocketProvider:
    """
    Read-only Angel One SmartAPI WebSocket V2 live-price provider.

    Safety rules:
    - Live quotes require an exchange timestamp.
    - Stale/future/invalid quotes are never stored as verified quotes.
    - Older out-of-order ticks never replace newer ticks.
    - A disconnected socket is never considered healthy.
    - REST LTP is NOT used as a substitute for verified WebSocket quotes.
    """

    EXCHANGE_TYPE_NSE_CM = 1
    MODE_LTP = 1

    def __init__(
        self,
        *,
        settings=None,
        rest_provider: AngelOneProvider | None = None,
        websocket_class=SmartWebSocketV2,
        max_quote_age_seconds: float = 15.0,
        max_future_seconds: float = 5.0,
        connect_timeout_seconds: float = 15.0,
        now_fn: Callable[[], datetime] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        if max_quote_age_seconds <= 0:
            raise ValueError("max_quote_age_seconds must be positive.")

        if max_future_seconds < 0:
            raise ValueError("max_future_seconds cannot be negative.")

        if connect_timeout_seconds <= 0:
            raise ValueError("connect_timeout_seconds must be positive.")

        self._settings = settings
        self._rest_provider = rest_provider or AngelOneProvider(
            settings=settings
        )

        self._websocket_class = websocket_class

        self._max_quote_age_seconds = float(max_quote_age_seconds)
        self._max_future_seconds = float(max_future_seconds)
        self._connect_timeout_seconds = float(connect_timeout_seconds)

        self._now_fn = now_fn or (lambda: datetime.now(IST))
        self._sleep_fn = sleep_fn or time.sleep

        self._socket = None
        self._thread: threading.Thread | None = None

        self._lock = threading.RLock()
        self._connection_event = threading.Event()
        self._stop_event = threading.Event()

        self._connected = False
        self._last_error: Exception | None = None

        self._latest_quotes: dict[str, LiveQuote] = {}
        self._token_to_ticker: dict[str, str] = {}
        self._ticker_to_token: dict[str, str] = {}

    @property
    def name(self) -> str:
        return "ANGEL_ONE_WS"

    @property
    def supports_verified_live_quote(self) -> bool:
        return True

    @property
    def is_connected(self) -> bool:
        with self._lock:
            return self._connected

    @property
    def last_error(self) -> Exception | None:
        with self._lock:
            return self._last_error

    @property
    def is_running(self) -> bool:
        thread = self._thread
        return bool(thread and thread.is_alive())

    @property
    def subscribed_tickers(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._ticker_to_token))

    def _now(self) -> datetime:
        value = self._now_fn()

        if not isinstance(value, datetime):
            raise RuntimeError("now_fn must return datetime.")

        if value.tzinfo is None:
            raise RuntimeError("now_fn must return timezone-aware datetime.")

        return value.astimezone(IST)

    @staticmethod
    def _normalize_ticker(ticker: str) -> str:
        value = str(ticker).strip().upper()

        if not value:
            raise ValueError("Ticker cannot be empty.")

        return value

    @staticmethod
    def _parse_exchange_timestamp(value: Any) -> datetime:
        try:
            milliseconds = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid exchange timestamp.") from exc

        if milliseconds <= 0:
            raise ValueError("Exchange timestamp must be positive.")

        return datetime.fromtimestamp(
            milliseconds / 1000.0,
            tz=timezone.utc,
        ).astimezone(IST)

    @staticmethod
    def _parse_price(value: Any) -> float:
        try:
            raw_price = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid last traded price.") from exc

        price = raw_price / 100.0

        if not isfinite(price) or price <= 0:
            raise ValueError(
                "Last traded price must be finite and greater than zero."
            )

        return price

    def _get_settings(self):
        if self._settings is not None:
            return self._settings

        getter = getattr(
            self._rest_provider,
            "_get_settings",
            None,
        )

        if not callable(getter):
            raise RuntimeError(
                "Angel One settings are unavailable."
            )

        return getter()

    def _build_socket(self):
        ensure_auth = getattr(
            self._rest_provider,
            "_ensure_authenticated",
            None,
        )

        if not callable(ensure_auth):
            raise RuntimeError(
                "Angel One REST provider cannot authenticate."
            )

        ensure_auth()

        settings = self._get_settings()

        client = getattr(
            self._rest_provider,
            "_client",
            None,
        )

        if client is None:
            raise RuntimeError(
                "Angel One authenticated client unavailable."
            )

        session = client.generateSession(
            settings.client_code,
            settings.mpin,
            pyotp.TOTP(
                settings.totp_secret
            ).now(),
        )

        if not isinstance(session, dict):
            raise RuntimeError(
                "Angel One authentication returned invalid response."
            )

        if session.get("status") is not True:
            raise RuntimeError(
                "Angel One WebSocket authentication failed."
            )

        data = session.get("data") or {}

        auth_token = data.get("jwtToken")
        feed_token = data.get("feedToken")

        if not auth_token:
            raise RuntimeError(
                "Angel One JWT token unavailable."
            )

        if not feed_token:
            raise RuntimeError(
                "Angel One feed token unavailable."
            )

        socket = self._websocket_class(
            auth_token,
            settings.api_key,
            settings.client_code,
            feed_token,
        )

        socket.on_open = self._on_open
        socket.on_data = self._on_data
        socket.on_error = self._on_error
        socket.on_close = self._on_close

        return socket

    def _on_open(self, wsapp) -> None:
        with self._lock:
            self._connected = True
            self._last_error = None

        self._connection_event.set()

        # Re-subscribe automatically after reconnect.
        try:
            self._resubscribe_all()
        except Exception as exc:
            with self._lock:
                self._last_error = exc

    def _on_error(self, wsapp, error) -> None:
        if isinstance(error, Exception):
            exc = error
        else:
            exc = RuntimeError(str(error))

        with self._lock:
            self._connected = False
            self._last_error = exc

        self._connection_event.set()

    def _on_close(self, wsapp, *args) -> None:
        with self._lock:
            self._connected = False

        self._connection_event.set()

    def _on_data(self, wsapp, message) -> None:
        try:
            if not isinstance(message, dict):
                raise ValueError(
                    "WebSocket message must be a dictionary."
                )

            token = str(
                message.get("token", "")
            ).strip()

            if not token:
                raise ValueError(
                    "WebSocket token missing."
                )

            with self._lock:
                ticker = self._token_to_ticker.get(token)

            # Ignore ticks we did not subscribe to.
            if ticker is None:
                return

            exchange_timestamp = (
                self._parse_exchange_timestamp(
                    message.get("exchange_timestamp")
                )
            )

            price = self._parse_price(
                message.get("last_traded_price")
            )

            quote = LiveQuote(
                ticker=ticker,
                price=price,
                exchange_timestamp=exchange_timestamp,
                received_at=self._now(),
                provider=self.name,
                symbol_token=token,
            )

            validate_live_quote(
                quote,
                max_age_seconds=self._max_quote_age_seconds,
                max_future_seconds=self._max_future_seconds,
            )

            with self._lock:
                previous = self._latest_quotes.get(ticker)

                if (
                    previous is not None
                    and quote.exchange_timestamp
                    < previous.exchange_timestamp
                ):
                    return

                self._latest_quotes[ticker] = quote
                self._last_error = None

        except Exception as exc:
            # Invalid/stale ticks are never promoted to verified quotes.
            with self._lock:
                self._last_error = exc

    def _connection_worker(self) -> None:
        try:
            socket = self._socket

            if socket is None:
                raise RuntimeError(
                    "WebSocket was not initialized."
                )

            socket.connect()

        except Exception as exc:
            if not self._stop_event.is_set():
                with self._lock:
                    self._connected = False
                    self._last_error = exc

                self._connection_event.set()

        finally:
            with self._lock:
                self._connected = False

    def start(self, *, wait_for_connection: bool = True) -> None:
        if self.is_running:
            return

        self._stop_event.clear()
        self._connection_event.clear()

        with self._lock:
            self._last_error = None

        self._socket = self._build_socket()

        self._thread = threading.Thread(
            target=self._connection_worker,
            name="angel-one-live-feed",
            daemon=True,
        )

        self._thread.start()

        if not wait_for_connection:
            return

        signalled = self._connection_event.wait(
            timeout=self._connect_timeout_seconds
        )

        if not signalled:
            self.stop()

            raise RuntimeError(
                "Angel One WebSocket connection timed out."
            )

        if not self.is_connected:
            error = self.last_error

            self.stop()

            if error is not None:
                raise RuntimeError(
                    "Angel One WebSocket connection failed."
                ) from error

            raise RuntimeError(
                "Angel One WebSocket closed before becoming ready."
            )

    def connect(self) -> None:
        """
        Compatibility alias.

        Unlike the SDK's blocking connect(), this starts our managed
        background WebSocket service.
        """
        self.start(wait_for_connection=True)

    def stop(self, *, join_timeout_seconds: float = 5.0) -> None:
        self._stop_event.set()

        socket = self._socket

        if socket is not None:
            close_method = getattr(
                socket,
                "close_connection",
                None,
            )

            if callable(close_method):
                try:
                    close_method()
                except Exception as exc:
                    with self._lock:
                        self._last_error = exc

        thread = self._thread

        if (
            thread is not None
            and thread.is_alive()
            and thread is not threading.current_thread()
        ):
            thread.join(
                timeout=join_timeout_seconds
            )

        with self._lock:
            self._connected = False

        self._socket = None
        self._thread = None

    def close(self) -> None:
        self.stop()

    def _resolve_token(
        self,
        ticker: str,
    ) -> tuple[str, str]:
        normalized_ticker = self._normalize_ticker(ticker)

        with self._lock:
            existing = self._ticker_to_token.get(
                normalized_ticker
            )

        if existing is not None:
            return normalized_ticker, existing

        resolver = getattr(
            self._rest_provider,
            "_resolve_symbol",
            None,
        )

        if not callable(resolver):
            raise RuntimeError(
                "Angel One symbol resolver unavailable."
            )

        exchange, _tradingsymbol, symboltoken = resolver(
            normalized_ticker
        )

        if exchange != "NSE":
            raise ValueError(
                "Current live-feed implementation "
                "supports NSE cash equities only."
            )

        token = str(symboltoken).strip()

        if not token:
            raise RuntimeError(
                "Angel One symbol token unavailable."
            )

        with self._lock:
            self._ticker_to_token[
                normalized_ticker
            ] = token

            self._token_to_ticker[
                token
            ] = normalized_ticker

        return normalized_ticker, token

    def _token_list(self, token: str):
        return [
            {
                "exchangeType": self.EXCHANGE_TYPE_NSE_CM,
                "tokens": [token],
            }
        ]

    def subscribe(
        self,
        ticker: str,
        *,
        correlation_id: str = "stock-intelligence",
    ) -> str:
        if self._socket is None:
            raise RuntimeError(
                "WebSocket service is not initialized."
            )

        normalized_ticker, token = self._resolve_token(
            ticker
        )

        self._socket.subscribe(
            correlation_id,
            self.MODE_LTP,
            self._token_list(token),
        )

        # Mapping was already stored by _resolve_token().
        assert normalized_ticker

        return token

    def unsubscribe(
        self,
        ticker: str,
        *,
        correlation_id: str = "stock-intelligence",
    ) -> None:
        normalized_ticker = self._normalize_ticker(
            ticker
        )

        with self._lock:
            token = self._ticker_to_token.get(
                normalized_ticker
            )

        if token is None:
            return

        socket = self._socket

        if socket is not None:
            socket.unsubscribe(
                correlation_id,
                self.MODE_LTP,
                self._token_list(token),
            )

        with self._lock:
            self._ticker_to_token.pop(
                normalized_ticker,
                None,
            )

            self._token_to_ticker.pop(
                token,
                None,
            )

            self._latest_quotes.pop(
                normalized_ticker,
                None,
            )

    def _resubscribe_all(
        self,
        *,
        correlation_id: str = "stock-intelligence-reconnect",
    ) -> None:
        socket = self._socket

        if socket is None:
            return

        with self._lock:
            tokens = tuple(
                self._ticker_to_token.values()
            )

        if not tokens:
            return

        socket.subscribe(
            correlation_id,
            self.MODE_LTP,
            [
                {
                    "exchangeType": self.EXCHANGE_TYPE_NSE_CM,
                    "tokens": list(tokens),
                }
            ],
        )

    def get_latest_quote(
        self,
        ticker: str,
    ) -> LiveQuote:
        normalized_ticker = self._normalize_ticker(
            ticker
        )

        if not self.is_connected:
            raise RuntimeError(
                "Angel One live feed is disconnected."
            )

        with self._lock:
            quote = self._latest_quotes.get(
                normalized_ticker
            )

        if quote is None:
            raise RuntimeError(
                "No verified live quote available "
                f"for {normalized_ticker}."
            )

        # Critical:
        # validate AGAIN at read time. A quote may have been fresh when
        # received but could have become stale since then.
        current_time = self._now()

        read_time_quote = LiveQuote(
            ticker=quote.ticker,
            price=quote.price,
            exchange_timestamp=quote.exchange_timestamp,
            received_at=current_time,
            provider=quote.provider,
            symbol_token=quote.symbol_token,
        )

        validate_live_quote(
            read_time_quote,
            max_age_seconds=self._max_quote_age_seconds,
            max_future_seconds=self._max_future_seconds,
        )

        return read_time_quote

    def has_fresh_quote(
        self,
        ticker: str,
    ) -> bool:
        try:
            self.get_latest_quote(ticker)
            return True
        except (RuntimeError, ValueError):
            return False