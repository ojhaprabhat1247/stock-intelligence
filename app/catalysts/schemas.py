from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class RawAnnouncement:
    symbol: str
    exchange: str
    title: str

    announcement_time: datetime | None = None
    description: str | None = None

    exchange_reference: str | None = None
    source_url: str | None = None

    category: str | None = None
    subcategory: str | None = None

    attachment_url: str | None = None

    company_name: str | None = None

    raw_metadata: dict[str, Any] = field(
        default_factory=dict
    )


@dataclass(frozen=True)
class NormalizedAnnouncement:
    announcement_id: str

    symbol: str
    exchange: str

    title: str
    normalized_text: str

    announcement_time: datetime | None

    exchange_reference: str | None
    source_url: str | None
    attachment_url: str | None

    category: str | None
    subcategory: str | None
    company_name: str | None

    verified_source: bool

    dedupe_key: str

    raw_metadata: dict[str, Any] = field(
        default_factory=dict
    )


@dataclass(frozen=True)
class ClassifiedAnnouncement:
    announcement: NormalizedAnnouncement

    event_type: str
    direction: str

    materiality: float
    confidence: float

    classification_evidence: tuple[str, ...] = ()

    event_value: float | None = None
    currency: str | None = None
    counterparty: str | None = None

    metadata: dict[str, Any] = field(
        default_factory=dict
    )