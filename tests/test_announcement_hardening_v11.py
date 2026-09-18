from datetime import datetime, timezone

from app.catalysts.announcement_classifier import (
    classify_announcement,
    is_routine_announcement,
)
from app.catalysts.announcement_deduplicator import (
    deduplicate_announcements,
)
from app.catalysts.announcement_normalizer import (
    normalize_announcement,
)
from app.catalysts.announcement_service import (
    AnnouncementService,
)
from app.catalysts.providers.nse_announcements import (
    map_nse_record,
)
from app.catalysts.schemas import (
    RawAnnouncement,
)


def _normalized(
    title: str,
    description: str = "",
    *,
    exchange: str = "NSE",
    timestamp: datetime | None = None,
):

    return normalize_announcement(
        RawAnnouncement(
            symbol="TEST",
            exchange=exchange,
            title=title,
            description=description,
            announcement_time=timestamp,
        )
    )


def test_takeover_regulation_not_treated_as_acquisition():

    item = classify_announcement(
        _normalized(
            "Disclosure under SEBI Takeover Regulations",
            (
                "Disclosure under SEBI "
                "Substantial Acquisition of "
                "Shares and Takeovers Regulations."
            ),
        )
    )

    assert (
        item.event_type
        == "OTHER_MATERIAL_EVENT"
    )

    assert item.direction == "NEUTRAL"

    assert (
        item.metadata[
            "catalyst_vote_eligible"
        ]
        is False
    )


def test_allotment_does_not_extract_random_money():

    item = classify_announcement(
        _normalized(
            "Allotment of Securities",
            (
                "Allotment of securities "
                "having face value Rs 10 each."
            ),
        )
    )

    assert item.event_value is None
    assert item.currency is None


def test_news_verification_does_not_extract_money():

    item = classify_announcement(
        _normalized(
            "News Verification",
            (
                "Clarification regarding "
                "media report mentioning "
                "Rs 0.1 crore."
            ),
        )
    )

    assert item.event_value is None


def test_routine_investor_meet_detected():

    item = _normalized(
        (
            "Analysts/Institutional Investor "
            "Meet/Con. Call Updates"
        )
    )

    assert (
        is_routine_announcement(
            item
        )
        is True
    )


def test_trading_window_detected_as_routine():

    item = _normalized(
        "Trading Window"
    )

    assert (
        is_routine_announcement(
            item
        )
        is True
    )


def test_other_event_does_not_vote():

    service = AnnouncementService()

    result = service.process_with_audit(
        [
            RawAnnouncement(
                symbol="TEST",
                exchange="NSE",
                title="General Updates",
                description=(
                    "General corporate update."
                ),
            )
        ]
    )

    assert len(result.events) == 0

    assert (
        result.audit
        .excluded_non_catalyst_count
        == 1
    )


def test_same_order_has_different_relative_materiality():

    normalized = _normalized(
        "Receipt of Order",
        (
            "Company received an order "
            "worth Rs 100 crore."
        ),
    )

    small_company = classify_announcement(
        normalized,
        annual_revenue_crore=500.0,
    )

    large_company = classify_announcement(
        normalized,
        annual_revenue_crore=100000.0,
    )

    assert (
        small_company.materiality
        > large_company.materiality
    )

    assert (
        small_company.metadata[
            "event_value_to_revenue_ratio"
        ]
        == 0.2
    )


def test_order_value_extraction_requires_order_context():

    item = classify_announcement(
        _normalized(
            "Receipt of Order",
            (
                "Company received an order "
                "worth Rs 500 crore."
            ),
        )
    )

    assert item.event_value == 500.0
    assert item.currency == "INR_CRORE"


def test_results_are_audited_and_excluded():

    service = AnnouncementService()

    result = service.process_with_audit(
        [
            RawAnnouncement(
                symbol="TEST",
                exchange="NSE",
                title="Financial Results",
                description=(
                    "Unaudited financial "
                    "results for the quarter."
                ),
            )
        ]
    )

    assert len(result.events) == 0

    assert (
        result.audit
        .excluded_results_count
        == 1
    )


def test_cross_exchange_wording_variant_deduplicates():

    when = datetime(
        2026,
        9,
        18,
        10,
        0,
        tzinfo=timezone.utc,
    )

    nse = classify_announcement(
        _normalized(
            "Receipt of Order",
            (
                "Company received order "
                "worth Rs 500 crore "
                "from customer."
            ),
            exchange="NSE",
            timestamp=when,
        )
    )

    bse = classify_announcement(
        _normalized(
            "Order Received",
            (
                "The company has received "
                "an order worth Rs 500 crore "
                "from its customer."
            ),
            exchange="BSE",
            timestamp=when,
        )
    )

    result = deduplicate_announcements(
        [
            nse,
            bse,
        ]
    )

    assert len(result) == 1


def test_nse_missing_reference_gets_auditable_fallback():

    result = map_nse_record(
        {
            "symbol": "TEST",
            "subject": "Receipt of Order",
            "details": (
                "Order received."
            ),
            "broadcastDateTime": (
                "18-Sep-2026 10:30:00"
            ),
            "attachment": (
                "https://example.test/a.pdf"
            ),
        }
    )

    assert result is not None

    assert (
        result.exchange_reference
        is not None
    )

    assert result.exchange_reference.startswith(
        "NSE-FALLBACK-"
    )

    assert (
        result.raw_metadata[
            "exchange_reference_kind"
        ]
        == "DETERMINISTIC_FALLBACK"
    )
    
def test_distinct_cross_exchange_order_values_do_not_merge():

    when = datetime(
        2026,
        9,
        18,
        10,
        0,
        tzinfo=timezone.utc,
    )

    first = classify_announcement(
        _normalized(
            "Receipt of Order",
            (
                "Company received an order "
                "worth Rs 500 crore."
            ),
            exchange="NSE",
            timestamp=when,
        )
    )

    second = classify_announcement(
        _normalized(
            "Order Received",
            (
                "Company received another order "
                "worth Rs 700 crore."
            ),
            exchange="BSE",
            timestamp=when,
        )
    )

    result = deduplicate_announcements(
        [
            first,
            second,
        ]
    )

    assert len(result) == 2