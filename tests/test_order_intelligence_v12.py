from datetime import datetime, timezone

from app.catalysts.announcement_classifier import (
    classify_announcement,
)
from app.catalysts.announcement_normalizer import (
    normalize_announcement,
)
from app.catalysts.providers.nse_announcements import (
    map_nse_record,
)
from app.catalysts.schemas import RawAnnouncement


def _announcement(
    title: str,
    description: str,
):
    raw = RawAnnouncement(
        symbol="TEST",
        exchange="NSE",
        title=title,
        description=description,
        announcement_time=datetime(
            2026,
            9,
            18,
            10,
            0,
            tzinfo=timezone.utc,
        ),
        exchange_reference="123456",
        source_url=None,
        category=None,
        subcategory=None,
        attachment_url=(
            "https://example.com/order.pdf"
        ),
        company_name="Test Limited",
        raw_metadata={},
    )

    return normalize_announcement(raw)


def test_exact_nse_order_category_detected():

    item = classify_announcement(
        _announcement(
            "Bagging/Receiving of orders/contracts",
            (
                "Test Limited has informed "
                "the Exchange about "
                "Bagging/Receiving of "
                "orders/contracts"
            ),
        )
    )

    assert item.event_type == "ORDER_CONTRACT"
    assert item.direction == "POSITIVE"
    assert item.event_value is None

    assert (
        item.metadata[
            "requires_attachment_enrichment"
        ]
        is True
    )


def test_bel_press_release_order_amount():

    item = classify_announcement(
        _announcement(
            "Press Release",
            (
                "BEL receives order worth "
                "Rs.1081 Crore."
            ),
        )
    )

    assert item.event_type == "ORDER_CONTRACT"
    assert item.event_value == 1081.0
    assert item.currency == "INR_CRORE"


def test_order_relative_materiality():

    item = classify_announcement(
        _announcement(
            "Press Release",
            (
                "Company receives order "
                "worth Rs.500 Crore."
            ),
        ),
        annual_revenue_crore=5000.0,
    )

    assert item.event_type == "ORDER_CONTRACT"
    assert item.event_value == 500.0

    assert (
        item.metadata[
            "event_value_to_revenue_ratio"
        ]
        == 0.1
    )

    assert item.materiality == 80.0


def test_small_order_penalized_relative_to_revenue():

    item = classify_announcement(
        _announcement(
            "Press Release",
            (
                "Company receives order "
                "worth Rs.100 Crore."
            ),
        ),
        annual_revenue_crore=100000.0,
    )

    assert item.event_type == "ORDER_CONTRACT"
    assert item.materiality == 47.0


def test_order_cancellation_negative():

    item = classify_announcement(
        _announcement(
            "Updates",
            (
                "The work order has been "
                "cancelled by the customer."
            ),
        )
    )

    assert (
        item.event_type
        == "ORDER_CANCELLATION"
    )

    assert item.direction == "NEGATIVE"


def test_allotment_money_not_order():

    item = classify_announcement(
        _announcement(
            "Allotment of Securities",
            (
                "Company allotted securities "
                "of face value Rs. 1,00,000 each."
            ),
        )
    )

    assert (
        item.event_type
        == "OTHER_MATERIAL_EVENT"
    )

    assert item.event_value is None


def test_partnership_inside_updates_detected():

    item = classify_announcement(
        _announcement(
            "Updates",
            (
                "Reliance Industries and "
                "Rolls-Royce announce strategic "
                "intent to partner and develop "
                "India's indigenous combat engine."
            ),
        )
    )

    assert (
        item.event_type
        == "PARTNERSHIP_JV"
    )

    assert item.direction == "NEUTRAL"

    assert (
        item.metadata[
            "catalyst_vote_eligible"
        ]
        is True
    )


def test_nse_seq_id_is_exchange_reference():

    record = {
        "symbol": "BEL",
        "desc": (
            "Bagging/Receiving of "
            "orders/contracts"
        ),
        "attchmntText": (
            "Bharat Electronics Limited "
            "has informed the Exchange "
            "about Bagging/Receiving of "
            "orders/contracts"
        ),
        "an_dt": (
            "17-Sep-2026 16:43:18"
        ),
        "sort_date": (
            "2026-09-17 16:43:18"
        ),
        "seq_id": "106783269",
        "attchmntFile": (
            "https://example.com/bel.pdf"
        ),
        "sm_name": (
            "Bharat Electronics Limited"
        ),
    }

    result = map_nse_record(record)

    assert result is not None

    assert (
        result.exchange_reference
        == "106783269"
    )

    assert (
        result.raw_metadata[
            "exchange_reference_kind"
        ]
        == "EXCHANGE_SEQUENCE_ID"
    )


def test_sort_date_not_used_as_exchange_id():

    record = {
        "symbol": "TEST",
        "desc": "Updates",
        "attchmntText": "General update",
        "an_dt": (
            "18-Sep-2026 10:00:00"
        ),
        "sort_date": (
            "2026-09-18 10:00:00"
        ),
    }

    result = map_nse_record(record)

    assert result is not None

    assert result.exchange_reference.startswith(
        "NSE-FALLBACK-"
    )

    assert (
        result.raw_metadata[
            "exchange_reference_kind"
        ]
        == "DETERMINISTIC_FALLBACK"
    )


def test_lakh_order_converted_to_crore():

    item = classify_announcement(
        _announcement(
            "Order Received",
            (
                "Company received an order "
                "worth Rs. 75 lakh."
            ),
        )
    )

    assert item.event_type == "ORDER_CONTRACT"
    assert item.event_value == 0.75
    assert item.currency == "INR_CRORE"