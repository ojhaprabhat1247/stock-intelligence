from datetime import datetime, timedelta, timezone

from app.catalysts.announcement_classifier import (
    classify_announcement,
)
from app.catalysts.announcement_deduplicator import (
    deduplicate_announcements,
)
from app.catalysts.announcement_normalizer import (
    normalize_announcement,
)
from app.catalysts.order_enricher import (
    extract_order_enrichment,
)
from app.catalysts.schemas import RawAnnouncement


def _classified(
    *,
    exchange="NSE",
    description=(
        "Company received order "
        "worth Rs 500 crore."
    ),
    timestamp=None,
):
    return classify_announcement(
        normalize_announcement(
            RawAnnouncement(
                symbol="TEST",
                exchange=exchange,
                title="Receipt of Order",
                description=description,
                announcement_time=timestamp,
            )
        )
    )


def test_extracts_order_value_crore():
    result = extract_order_enrichment(
        "The company received an order "
        "worth Rs. 1,081 Crore."
    )

    assert result.event_value_crore == 1081.0
    assert result.currency == "INR_CRORE"


def test_extracts_lakh_as_crore():
    result = extract_order_enrichment(
        "Company received work order "
        "worth INR 500 lakh."
    )

    assert result.event_value_crore == 5.0


def test_does_not_extract_unrelated_money():
    result = extract_order_enrichment(
        "Revenue was Rs 500 crore "
        "during the financial year."
    )

    assert result.event_value_crore is None


def test_enriched_value_drives_relative_materiality():
    item = normalize_announcement(
        RawAnnouncement(
            symbol="TEST",
            exchange="NSE",
            title="Receipt of Order",
            description=(
                "Company received an order."
            ),
        )
    )

    result = classify_announcement(
        item,
        annual_revenue_crore=5000.0,
        enriched_event_value_crore=500.0,
        enriched_currency="INR_CRORE",
    )

    assert result.event_value == 500.0
    assert (
        result.metadata[
            "event_value_to_revenue_ratio"
        ]
        == 0.1
    )
    assert result.materiality == 80.0


def test_attachment_can_verify_summary_value():
    item = normalize_announcement(
        RawAnnouncement(
            symbol="TEST",
            exchange="NSE",
            title="Receipt of Order",
            description=(
                "Company received order "
                "worth Rs 500 crore."
            ),
        )
    )

    result = classify_announcement(
        item,
        enriched_event_value_crore=500.0,
        enriched_currency="INR_CRORE",
    )

    assert result.event_value == 500.0
    assert (
        result.metadata[
            "attachment_value_status"
        ]
        == "VERIFIED_BY_ATTACHMENT"
    )


def test_attachment_conflict_preserves_summary_value():
    item = normalize_announcement(
        RawAnnouncement(
            symbol="TEST",
            exchange="NSE",
            title="Receipt of Order",
            description=(
                "Company received order "
                "worth Rs 500 crore."
            ),
        )
    )

    result = classify_announcement(
        item,
        enriched_event_value_crore=900.0,
        enriched_currency="INR_CRORE",
    )

    assert result.event_value == 500.0

    assert (
        result.metadata[
            "attachment_value_status"
        ]
        == "ATTACHMENT_VALUE_CONFLICT"
    )


def test_cross_exchange_duplicate_without_time():
    result = deduplicate_announcements(
        [
            _classified(exchange="NSE"),
            _classified(exchange="BSE"),
        ]
    )

    assert len(result) == 1


def test_same_generic_order_different_dates_survives():
    first = datetime(
        2026,
        6,
        1,
        tzinfo=timezone.utc,
    )

    second = first + timedelta(days=10)

    result = deduplicate_announcements(
        [
            _classified(timestamp=first),
            _classified(timestamp=second),
        ]
    )

    assert len(result) == 2


def test_same_day_different_order_values_survive():
    timestamp = datetime(
        2026,
        6,
        1,
        tzinfo=timezone.utc,
    )

    first = _classified(
        description=(
            "Company received order "
            "worth Rs 500 crore."
        ),
        timestamp=timestamp,
    )

    second = _classified(
        description=(
            "Company received order "
            "worth Rs 900 crore."
        ),
        timestamp=(
            timestamp
            + timedelta(hours=2)
        ),
    )

    result = deduplicate_announcements(
        [first, second]
    )

    assert len(result) == 2


def test_naive_and_aware_datetime_do_not_crash():
    naive = datetime(
        2026,
        6,
        1,
        10,
        0,
    )

    aware = datetime(
        2026,
        6,
        1,
        10,
        0,
        tzinfo=timezone.utc,
    )

    result = deduplicate_announcements(
        [
            _classified(timestamp=naive),
            _classified(timestamp=aware),
        ]
    )

    assert isinstance(result, list)