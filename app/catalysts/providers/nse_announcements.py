from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from typing import Any, Callable, Iterable

from app.catalysts.schemas import RawAnnouncement


NSE_ANNOUNCEMENT_PROVIDER_VERSION = "nse-announcement-provider-v1.2"

class NSEAnnouncementProviderError(RuntimeError):
    """Raised when the NSE announcement provider cannot process data safely."""

def _first(
    record: dict[str, Any],
    *keys: str,
) -> Any:
    for key in keys:
        value = record.get(key)
        if value not in (None, "", "-"):
            return value
    return None


def _text(value: Any) -> str | None:
    if value is None:
        return None

    cleaned = " ".join(
        str(value).split()
    ).strip()

    if not cleaned or cleaned == "-":
        return None

    return cleaned


def _timestamp(value: Any) -> datetime | None:
    if value in (None, "", "-"):
        return None

    if isinstance(value, datetime):
        return _exchange_time_to_utc(value)

    raw = str(value).strip()

    formats = (
        "%d-%b-%Y %H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%d-%m-%Y %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
    )

    for fmt in formats:
        try:
            return _exchange_time_to_utc(datetime.strptime(
                raw,
                fmt,
            ))
        except ValueError:
            continue

    try:
        return _exchange_time_to_utc(datetime.fromisoformat(raw))
    except ValueError:
        return None


def _exchange_time_to_utc(value: datetime) -> datetime:
    """NSE broadcast times without an offset are exchange-local times."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo("Asia/Kolkata"))
    return value.astimezone(timezone.utc)


def _fallback_reference(
    record: dict[str, Any],
) -> str:
    symbol = _text(
        _first(
            record,
            "symbol",
            "sm_symbol",
        )
    ) or ""

    subject = _text(
        _first(
            record,
            "desc",
            "subject",
            "title",
        )
    ) or ""

    broadcast = _text(
        _first(
            record,
            "an_dt",
            "broadcastDateTime",
            "sort_date",
            "dt",
        )
    ) or ""

    attachment = _text(
        _first(
            record,
            "attchmntFile",
            "attachment",
            "attachment_url",
        )
    ) or ""

    payload = "|".join(
        (
            symbol.upper(),
            subject.lower(),
            broadcast,
            attachment,
        )
    )

    digest = hashlib.sha256(
        payload.encode("utf-8")
    ).hexdigest()[:20]

    return f"NSE-FALLBACK-{digest}"


def _exchange_reference(
    record: dict[str, Any],
) -> tuple[str, str]:

    # NSE corporate-announcement payload exposes
    # seq_id as the stable announcement sequence ID.
    reference = _text(
        _first(
            record,
            "seq_id",
            "seqId",
            "seqNo",
            "exchangeReference",
            "announcementId",
            "anId",
            "an_id",
            "id",
        )
    )

    if reference:
        return reference, "EXCHANGE_SEQUENCE_ID"

    return (
        _fallback_reference(record),
        "DETERMINISTIC_FALLBACK",
    )


def map_nse_record(
    record: dict[str, Any],
) -> RawAnnouncement | None:

    if not isinstance(record, dict):
        return None

    symbol = _text(
        _first(
            record,
            "symbol",
            "sm_symbol",
        )
    )

    title = _text(
        _first(
            record,
            "desc",
            "subject",
            "title",
        )
    )

    description = _text(
        _first(
            record,
            "attchmntText",
            "details",
            "description",
            "remarks",
        )
    )

    if not symbol or not title:
        return None

    reference, reference_kind = (
        _exchange_reference(record)
    )

    attachment_url = _text(
        _first(
            record,
            "attchmntFile",
            "attachment",
            "attachment_url",
        )
    )

    source_url = _text(
        _first(
            record,
            "source_url",
            "sourceUrl",
        )
    )

    announcement_time = _timestamp(
        _first(
            record,
            "an_dt",
            "broadcastDateTime",
            "sort_date",
            "dt",
        )
    )

    return RawAnnouncement(
        symbol=symbol.upper(),
        exchange="NSE",
        title=title,
        announcement_time=announcement_time,
        description=description,
        exchange_reference=reference,
        source_url=source_url,
        category=_text(
            _first(
                record,
                "category",
                "cat",
            )
        ),
        subcategory=_text(
            _first(
                record,
                "subcategory",
                "subCategory",
            )
        ),
        attachment_url=attachment_url,
        company_name=_text(
            _first(
                record,
                "sm_name",
                "companyName",
                "company_name",
            )
        ),
        raw_metadata={
            "provider_version": (
                NSE_ANNOUNCEMENT_PROVIDER_VERSION
            ),
            "exchange_reference_kind": (
                reference_kind
            ),
            "industry": _text(
                record.get("smIndustry")
            ),
            "isin": _text(
                record.get("sm_isin")
            ),
            "raw_record": dict(record),
        },
    )


class NSEAnnouncementProvider:

    def __init__(
        self,
        transport: Callable[..., Iterable[dict[str, Any]]],
    ) -> None:
        self.transport = transport

    def get(
        self,
        symbol: str,
        **kwargs: Any,
    ) -> list[RawAnnouncement]:

        normalized_symbol = (
            str(symbol)
            .strip()
            .upper()
        )

        if not normalized_symbol:
            return []

        try:
            payload = self.transport(
                symbol=normalized_symbol,
                **kwargs,
            )
        except TypeError:
            payload = self.transport(
                normalized_symbol,
                **kwargs,
            )

        if payload is None:
            return []

        # Backward-compatible transport handling:
        # 1. direct list/iterable of NSE records
        # 2. NSE-style {"data": [...]} payload
        if isinstance(payload, dict):
            records = payload.get("data")

            if not isinstance(records, list):
                return []
        else:
            records = payload

        announcements: list[
            RawAnnouncement
        ] = []

        for record in records:
            if not isinstance(record, dict):
                continue

            mapped = map_nse_record(
                record
            )

            if mapped is not None:
                announcements.append(
                    mapped
                )

        return announcements
            
