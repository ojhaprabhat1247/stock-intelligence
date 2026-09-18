from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from app.catalysts.schemas import (
    NormalizedAnnouncement,
    RawAnnouncement,
)


OFFICIAL_EXCHANGES = {
    "NSE",
    "BSE",
}


def _clean_text(
    value: str | None,
) -> str:

    if value is None:
        return ""

    text = str(value)

    text = text.replace(
        "\u00a0",
        " ",
    )

    text = re.sub(
        r"\s+",
        " ",
        text,
    )

    return text.strip()


def _symbol(
    value: str,
) -> str:

    return (
        _clean_text(value)
        .upper()
    )


def _exchange(
    value: str,
) -> str:

    return (
        _clean_text(value)
        .upper()
    )


def _timestamp(
    value: datetime | None,
) -> datetime | None:

    if value is None:
        return None

    if value.tzinfo is None:
        return value.replace(
            tzinfo=timezone.utc
        )

    return value


def _classification_text(
    raw: RawAnnouncement,
) -> str:

    parts = [
        raw.title,
        raw.description,
        raw.category,
        raw.subcategory,
    ]

    return _clean_text(
        " ".join(
            str(part)
            for part in parts
            if part
        )
    )


def _hash(
    value: str,
) -> str:

    return hashlib.sha256(
        value.encode(
            "utf-8"
        )
    ).hexdigest()


def _build_announcement_id(
    raw: RawAnnouncement,
    symbol: str,
    exchange: str,
    timestamp: datetime | None,
) -> str:

    reference = _clean_text(
        raw.exchange_reference
    )

    if reference:
        return (
            f"{exchange}:"
            f"{symbol}:"
            f"{reference}"
        )

    timestamp_text = (
        timestamp.isoformat()
        if timestamp
        else "UNKNOWN_TIME"
    )

    fingerprint = _hash(
        "|".join(
            (
                exchange,
                symbol,
                timestamp_text,
                _clean_text(
                    raw.title
                ).lower(),
            )
        )
    )[:24]

    return (
        f"{exchange}:"
        f"{symbol}:"
        f"{fingerprint}"
    )


def _build_dedupe_key(
    symbol: str,
    title: str,
    description: str | None,
) -> str:

    text = _clean_text(
        f"{title} "
        f"{description or ''}"
    ).lower()

    # Remove punctuation differences which often
    # occur between NSE/BSE copies of the same filing.
    text = re.sub(
        r"[^a-z0-9₹%]+",
        " ",
        text,
    )

    text = re.sub(
        r"\s+",
        " ",
        text,
    ).strip()

    fingerprint = _hash(
        f"{symbol}|{text}"
    )[:32]

    return (
        f"{symbol}:"
        f"{fingerprint}"
    )


def normalize_announcement(
    raw: RawAnnouncement,
) -> NormalizedAnnouncement:

    symbol = _symbol(
        raw.symbol
    )

    exchange = _exchange(
        raw.exchange
    )

    title = _clean_text(
        raw.title
    )

    if not symbol:
        raise ValueError(
            "Announcement symbol is required."
        )

    if not exchange:
        raise ValueError(
            "Announcement exchange is required."
        )

    if not title:
        raise ValueError(
            "Announcement title is required."
        )

    timestamp = _timestamp(
        raw.announcement_time
    )

    normalized_text = (
        _classification_text(
            raw
        )
    )

    announcement_id = (
        _build_announcement_id(
            raw,
            symbol,
            exchange,
            timestamp,
        )
    )

    dedupe_key = (
        _build_dedupe_key(
            symbol,
            title,
            raw.description,
        )
    )

    return NormalizedAnnouncement(
        announcement_id=announcement_id,

        symbol=symbol,
        exchange=exchange,

        title=title,
        normalized_text=normalized_text,

        announcement_time=timestamp,

        exchange_reference=_clean_text(
            raw.exchange_reference
        ) or None,

        source_url=_clean_text(
            raw.source_url
        ) or None,

        attachment_url=_clean_text(
            raw.attachment_url
        ) or None,

        category=_clean_text(
            raw.category
        ) or None,

        subcategory=_clean_text(
            raw.subcategory
        ) or None,

        company_name=_clean_text(
            raw.company_name
        ) or None,

        verified_source=(
            exchange
            in OFFICIAL_EXCHANGES
        ),

        dedupe_key=dedupe_key,

        raw_metadata=dict(
            raw.raw_metadata
        ),
    )