from app.catalysts.announcement_service import (
    AnnouncementService,
)
from app.catalysts.schemas import (
    RawAnnouncement,
)


def test_service_builds_deduplicated_events():

    service = AnnouncementService()

    records = [
        RawAnnouncement(
            symbol="TEST",
            exchange="NSE",
            title="Receipt of Order",
            description=(
                "Company received order "
                "worth Rs 500 crore."
            ),
        ),

        RawAnnouncement(
            symbol="TEST",
            exchange="BSE",
            title="Receipt of Order",
            description=(
                "Company received order "
                "worth Rs 500 crore."
            ),
        ),
    ]

    events = (
        service.build_catalyst_events(
            records
        )
    )

    assert len(events) == 1

    assert (
        events[0].event_type
        == "CONTRACT_WIN"
    )

    assert (
        events[0].direction
        == "POSITIVE"
    )


def test_service_skips_malformed_record():

    service = AnnouncementService()

    records = [
        RawAnnouncement(
            symbol="",
            exchange="NSE",
            title="Invalid",
        ),

        RawAnnouncement(
            symbol="TEST",
            exchange="NSE",
            title="Capacity Expansion",
            description=(
                "Company announced "
                "capacity expansion."
            ),
        ),
    ]

    events = (
        service.build_catalyst_events(
            records
        )
    )

    assert len(events) == 1

    assert (
        events[0].event_type
        == "CAPACITY_EXPANSION"
    )