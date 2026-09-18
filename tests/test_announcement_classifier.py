from app.catalysts.announcement_classifier import (
    classify_announcement,
)
from app.catalysts.announcement_normalizer import (
    normalize_announcement,
)
from app.catalysts.schemas import (
    RawAnnouncement,
)


def _classify(
    title: str,
    description: str = "",
):

    raw = RawAnnouncement(
        symbol="TEST",
        exchange="NSE",
        title=title,
        description=description,
    )

    return classify_announcement(
        normalize_announcement(
            raw
        )
    )


def test_order_received_is_positive():

    result = _classify(
        "Receipt of Order",
        (
            "Company has received an "
            "order worth Rs 500 crore."
        ),
    )

    assert (
        result.event_type
        == "ORDER_CONTRACT"
    )

    assert result.direction == "POSITIVE"

    assert result.event_value == 500.0

    assert result.currency == "INR_CRORE"


def test_order_cancellation_is_negative():

    result = _classify(
        "Cancellation of Order",
        (
            "Customer has cancelled "
            "the order."
        ),
    )

    assert (
        result.event_type
        == "ORDER_CANCELLATION"
    )

    assert result.direction == "NEGATIVE"


def test_regulatory_rejection_is_negative():

    result = _classify(
        "Regulatory Update",
        "Approval has been rejected.",
    )

    assert (
        result.event_type
        == "REGULATORY_SETBACK"
    )

    assert result.direction == "NEGATIVE"


def test_ambiguous_partnership_remains_neutral():

    result = _classify(
        "Strategic Partnership",
        (
            "Company entered into a "
            "strategic partnership."
        ),
    )

    assert (
        result.event_type
        == "PARTNERSHIP_JV"
    )

    assert result.direction == "NEUTRAL"


def test_capacity_expansion_is_positive():

    result = _classify(
        "Capacity Expansion",
        (
            "Company announced capacity "
            "expansion at its facility."
        ),
    )

    assert (
        result.event_type
        == "CAPACITY_EXPANSION"
    )

    assert result.direction == "POSITIVE"