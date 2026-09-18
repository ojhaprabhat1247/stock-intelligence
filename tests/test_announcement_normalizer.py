from datetime import datetime, timezone

import pytest

from app.catalysts.announcement_normalizer import (
    normalize_announcement,
)
from app.catalysts.schemas import (
    RawAnnouncement,
)


def test_normalizes_official_nse_announcement():

    raw = RawAnnouncement(
        symbol=" reliance ",
        exchange="nse",
        title="  Receipt   of Order  ",
        description="Order received from customer.",
        announcement_time=datetime(
            2026,
            9,
            18,
            10,
            30,
            tzinfo=timezone.utc,
        ),
        exchange_reference="ABC123",
    )

    result = normalize_announcement(
        raw
    )

    assert result.symbol == "RELIANCE"
    assert result.exchange == "NSE"
    assert result.title == "Receipt of Order"

    assert result.verified_source is True

    assert (
        result.announcement_id
        == "NSE:RELIANCE:ABC123"
    )

    assert result.dedupe_key


def test_rejects_missing_symbol():

    raw = RawAnnouncement(
        symbol="",
        exchange="NSE",
        title="Order received",
    )

    with pytest.raises(
        ValueError
    ):
        normalize_announcement(
            raw
        )


def test_non_exchange_source_not_verified():

    raw = RawAnnouncement(
        symbol="ABC",
        exchange="MEDIA",
        title="Company update",
    )

    result = normalize_announcement(
        raw
    )

    assert (
        result.verified_source
        is False
    )