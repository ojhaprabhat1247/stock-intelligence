from __future__ import annotations

from app.analysis.catalyst_engine import (
    CatalystEvent,
)

from app.catalysts.schemas import (
    ClassifiedAnnouncement,
)


ANNOUNCEMENT_ADAPTER_VERSION = (
    "official-announcement-catalyst-v1.0"
)


EVENT_TYPE_MAP = {
    "ORDER_CONTRACT": "CONTRACT_WIN",
    "ORDER_CANCELLATION": "MAJOR_ORDER",
    "CAPACITY_EXPANSION": "CAPACITY_EXPANSION",
    "NEW_PLANT_FACILITY": "CAPACITY_EXPANSION",
    "NEW_PRODUCT_LAUNCH": "NEW_PRODUCT",
    "REGULATORY_APPROVAL": "REGULATORY_APPROVAL",
    "REGULATORY_SETBACK": "REGULATORY_APPROVAL",
    "PARTNERSHIP_JV": "PARTNERSHIP",
    "ACQUISITION_MERGER": "OTHER",
    "DIVESTMENT": "OTHER",
    "MANAGEMENT_GUIDANCE": "GUIDANCE",
    "FUND_RAISE": "OTHER",
    "CORPORATE_ACTION": "OTHER",
    "OTHER_MATERIAL_EVENT": "OTHER",
}


def announcement_to_catalyst_event(
    item: ClassifiedAnnouncement,
) -> CatalystEvent:

    announcement = (
        item.announcement
    )

    catalyst_event_type = (
        EVENT_TYPE_MAP.get(
            item.event_type,
            "OTHER",
        )
    )

    return CatalystEvent(
        event_id=(
            "OFFICIAL_ANNOUNCEMENT:"
            f"{announcement.announcement_id}"
        ),

        event_type=(
            catalyst_event_type
        ),

        direction=item.direction,

        materiality=(
            item.materiality
        ),

        confidence=(
            item.confidence
        ),

        published_at=(
            announcement.announcement_time
        ),

        source=(
            f"{announcement.exchange}"
            "_OFFICIAL_ANNOUNCEMENT"
        ),

        title=(
            announcement.title
        ),

        metadata={
            "adapter_version": (
                ANNOUNCEMENT_ADAPTER_VERSION
            ),

            "symbol": (
                announcement.symbol
            ),

            "exchange": (
                announcement.exchange
            ),

            "original_event_type": (
                item.event_type
            ),

            "catalyst_event_type": (
                catalyst_event_type
            ),

            "verified_source": (
                announcement.verified_source
            ),

            "exchange_reference": (
                announcement.exchange_reference
            ),

            "source_url": (
                announcement.source_url
            ),

            "attachment_url": (
                announcement.attachment_url
            ),

            "event_value": (
                item.event_value
            ),

            "currency": (
                item.currency
            ),

            "counterparty": (
                item.counterparty
            ),

            "dedupe_key": (
                announcement.dedupe_key
            ),

            "classification_evidence": (
                item.classification_evidence
            ),

            "classifier_metadata": dict(
                item.metadata
            ),
        },
    )


def announcements_to_catalyst_events(
    announcements: list[
        ClassifiedAnnouncement
    ],
) -> tuple[CatalystEvent, ...]:

    return tuple(
        announcement_to_catalyst_event(
            item
        )
        for item in announcements
    )