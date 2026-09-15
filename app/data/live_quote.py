from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from zoneinfo import ZoneInfo


IST = ZoneInfo("Asia/Kolkata")


@dataclass(frozen=True)
class LiveQuote:
    ticker: str
    price: float
    exchange_timestamp: datetime
    received_at: datetime
    provider: str
    symbol_token: str

    @property
    def age_seconds(self) -> float:
        return (
            self.received_at
            - self.exchange_timestamp
        ).total_seconds()


def _to_ist(
    value: datetime,
) -> datetime:

    if not isinstance(value, datetime):
        raise ValueError(
            "Timestamp must be a datetime."
        )

    if value.tzinfo is None:
        raise ValueError(
            "Timestamp must be timezone-aware."
        )

    return value.astimezone(IST)


def validate_live_quote(
    quote: LiveQuote,
    *,
    max_age_seconds: float = 15.0,
    max_future_seconds: float = 5.0,
) -> None:

    if not isinstance(quote, LiveQuote):
        raise ValueError(
            "quote must be a LiveQuote."
        )

    ticker = str(
        quote.ticker
    ).strip()

    provider = str(
        quote.provider
    ).strip()

    symbol_token = str(
        quote.symbol_token
    ).strip()

    if not ticker:
        raise ValueError(
            "Live quote ticker cannot be empty."
        )

    if not provider:
        raise ValueError(
            "Live quote provider cannot be empty."
        )

    if not symbol_token:
        raise ValueError(
            "Live quote symbol token cannot be empty."
        )

    try:
        price = float(
            quote.price
        )
    except (
        TypeError,
        ValueError,
    ) as exc:
        raise ValueError(
            "Live quote price must be numeric."
        ) from exc

    if (
        not isfinite(price)
        or price <= 0
    ):
        raise ValueError(
            "Live quote price must be "
            "finite and greater than zero."
        )

    if max_age_seconds <= 0:
        raise ValueError(
            "max_age_seconds must be positive."
        )

    if max_future_seconds < 0:
        raise ValueError(
            "max_future_seconds cannot be negative."
        )

    exchange_timestamp = _to_ist(
        quote.exchange_timestamp
    )

    received_at = _to_ist(
        quote.received_at
    )

    age_seconds = (
        received_at
        - exchange_timestamp
    ).total_seconds()

    if age_seconds < -max_future_seconds:
        raise ValueError(
            "Live quote exchange timestamp "
            "is too far in the future."
        )

    if age_seconds > max_age_seconds:
        raise ValueError(
            "Live quote is stale: "
            f"{age_seconds:.3f} seconds old."
        )