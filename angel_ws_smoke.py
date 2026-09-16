from __future__ import annotations

import time
from datetime import datetime
from zoneinfo import ZoneInfo

from app.data.providers.angel_one import AngelOneProvider
from app.data.providers.angel_one_websocket import (
    AngelOneWebSocketProvider,
)


IST = ZoneInfo("Asia/Kolkata")

TICKER = "RELIANCE.NS"
WAIT_SECONDS = 30


def main() -> None:
    print("=" * 60)
    print("ANGEL ONE VERIFIED WEBSOCKET SMOKE TEST")
    print("=" * 60)

    rest_provider = AngelOneProvider()

    live_provider = AngelOneWebSocketProvider(
        rest_provider=rest_provider,
        max_quote_age_seconds=15.0,
        max_future_seconds=5.0,
        connect_timeout_seconds=15.0,
    )

    try:
        print(f"\nTicker: {TICKER}")

        print("\n[1] Resolving instrument...")

        exchange, tradingsymbol, token = (
            rest_provider._resolve_symbol(TICKER)
        )

        print(f"Exchange      : {exchange}")
        print(f"TradingSymbol : {tradingsymbol}")
        print(f"Token         : {token}")

        print("\n[2] Starting WebSocket...")

        live_provider.start(
            wait_for_connection=True
        )

        print(
            "Connected      :",
            live_provider.is_connected,
        )

        if not live_provider.is_connected:
            raise RuntimeError(
                "WebSocket did not reach connected state."
            )

        print("\n[3] Subscribing...")

        subscribed_token = (
            live_provider.subscribe(TICKER)
        )

        print(
            "Subscribed     :",
            TICKER,
        )

        print(
            "Token          :",
            subscribed_token,
        )

        print(
            "Registry       :",
            live_provider.subscribed_tickers,
        )

        print(
            f"\n[4] Waiting up to "
            f"{WAIT_SECONDS}s for verified tick..."
        )

        deadline = time.monotonic() + WAIT_SECONDS

        quote = None
        last_error = None

        while time.monotonic() < deadline:
            try:
                quote = (
                    live_provider
                    .get_latest_quote(TICKER)
                )

                break

            except (
                RuntimeError,
                ValueError,
            ) as exc:
                last_error = exc
                time.sleep(0.5)

        if quote is None:
            print(
                "\nNo verified fresh tick "
                "was available."
            )

            if last_error is not None:
                print(
                    "Last quote error:",
                    last_error,
                )

            if live_provider.last_error is not None:
                print(
                    "Feed error:",
                    live_provider.last_error,
                )

            raise RuntimeError(
                "LIVE QUOTE VALIDATION FAILED. "
                "No recommendation should be produced."
            )

        now = datetime.now(IST)

        exchange_age = (
            now - quote.exchange_timestamp
        ).total_seconds()

        receive_delay = (
            quote.received_at
            - quote.exchange_timestamp
        ).total_seconds()

        print("\n" + "=" * 60)
        print("VERIFIED LIVE QUOTE")
        print("=" * 60)

        print(
            "Ticker              :",
            quote.ticker,
        )

        print(
            "Provider            :",
            quote.provider,
        )

        print(
            "Symbol Token        :",
            quote.symbol_token,
        )

        print(
            "Price               :",
            quote.price,
        )

        print(
            "Exchange Timestamp  :",
            quote.exchange_timestamp.isoformat(),
        )

        print(
            "Read Timestamp      :",
            quote.received_at.isoformat(),
        )

        print(
            "Current IST         :",
            now.isoformat(),
        )

        print(
            "Quote Age Seconds   :",
            round(exchange_age, 3),
        )

        print(
            "Exchange→Read Delay :",
            round(receive_delay, 3),
        )

        print(
            "Connected           :",
            live_provider.is_connected,
        )

        print(
            "Fresh Quote         :",
            live_provider.has_fresh_quote(
                TICKER
            ),
        )

        print("\n" + "=" * 60)
        print("REAL WEBSOCKET VALIDATION: OK")
        print("=" * 60)

    except KeyboardInterrupt:
        print("\nSmoke test cancelled.")

    except Exception as exc:
        print("\n" + "=" * 60)
        print("REAL WEBSOCKET VALIDATION: BLOCKED")
        print("=" * 60)

        print(
            type(exc).__name__ + ":",
            exc,
        )

        print(
            "\nThis is fail-closed behavior."
        )

    finally:
        print("\nClosing WebSocket...")

        live_provider.close()

        print(
            "Connected after close:",
            live_provider.is_connected,
        )


if __name__ == "__main__":
    main()