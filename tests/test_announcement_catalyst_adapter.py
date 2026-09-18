from app.analysis.announcement_catalyst_adapter import (
    announcement_to_catalyst_event,
)
from app.catalysts.announcement_classifier import (
    classify_announcement,
)
from app.catalysts.announcement_normalizer import (
    normalize_announcement,
)
from app.catalysts.schemas import (
    RawAnnouncement,
)


def test_order_maps_to_existing_catalyst_contract():

    raw = RawAnnouncement(
        symbol="TEST",
        exchange="NSE",
        title="Receipt of Order",
        description=(
            "Company received order "
            "worth Rs 500 crore."
        ),
        exchange_reference="ORDER123",
    )

    classified = classify_announcement(
        normalize_announcement(
            raw
        )
    )

    event = (
        announcement_to_catalyst_event(
            classified
        )
    )

    assert (
        event.event_type
        == "CONTRACT_WIN"
    )

    assert event.direction == "POSITIVE"

    assert (
        event.source
        == "NSE_OFFICIAL_ANNOUNCEMENT"
    )

    assert (
        event.metadata[
            "original_event_type"
        ]
        == "ORDER_CONTRACT"
    )

    assert (
        event.metadata[
            "verified_source"
        ]
        is True
    )


def test_order_cancellation_stays_negative():

    raw = RawAnnouncement(
        symbol="TEST",
        exchange="NSE",
        title="Cancellation of Order",
        description=(
            "Customer cancelled "
            "the order."
        ),
    )

    classified = classify_announcement(
        normalize_announcement(
            raw
        )
    )

    event = (
        announcement_to_catalyst_event(
            classified
        )
    )

    assert event.direction == "NEGATIVE"