from app.catalysts.announcement_classifier import (
    classify_announcement,
)
from app.catalysts.announcement_deduplicator import (
    deduplicate_announcements,
)
from app.catalysts.announcement_normalizer import (
    normalize_announcement,
)
from app.catalysts.schemas import (
    RawAnnouncement,
)


def _item(
    exchange: str,
):

    raw = RawAnnouncement(
        symbol="TEST",
        exchange=exchange,
        title="Receipt of Order",
        description=(
            "Company received order "
            "worth Rs 500 crore."
        ),
    )

    return classify_announcement(
        normalize_announcement(
            raw
        )
    )


def test_same_nse_bse_event_is_deduplicated():

    nse = _item(
        "NSE"
    )

    bse = _item(
        "BSE"
    )

    result = (
        deduplicate_announcements(
            [
                nse,
                bse,
            ]
        )
    )

    assert len(result) == 1