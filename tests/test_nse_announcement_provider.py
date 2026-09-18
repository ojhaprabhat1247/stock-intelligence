from app.catalysts.providers.nse_announcements import (
    NSEAnnouncementProvider,
    map_nse_record,
)


def test_maps_nse_announcement():

    record = {
        "symbol": "TEST",
        "companyName": "Test Limited",
        "subject": "Receipt of Order",
        "details": (
            "Company received an order "
            "worth Rs 500 crore."
        ),
        "broadcastDateTime": (
            "18-Sep-2026 10:30:00"
        ),
        "seqId": "12345",
        "attachment": "filing.pdf",
    }

    result = map_nse_record(
        record
    )

    assert result is not None

    assert result.symbol == "TEST"
    assert result.exchange == "NSE"

    assert (
        result.title
        == "Receipt of Order"
    )

    assert (
        result.exchange_reference
        == "12345"
    )

    assert result.announcement_time is not None


def test_financial_results_are_preserved_by_provider():

    record = {
        "symbol": "TEST",
        "subject": "Financial Results",
        "details": (
            "Unaudited financial results "
            "for the quarter."
        ),
    }

    result = map_nse_record(
        record
    )

    assert result is not None

    assert (
        result.title
        == "Financial Results"
    )

    assert result.exchange == "NSE"

def test_provider_uses_injected_transport():

    def transport(
        symbol: str,
    ):
        assert symbol == "TEST"

        return {
            "data": [
                {
                    "symbol": "TEST",
                    "subject": (
                        "Capacity Expansion"
                    ),
                    "details": (
                        "Company announced "
                        "capacity expansion."
                    ),
                    "seqId": "ABC",
                }
            ]
        }

    provider = (
        NSEAnnouncementProvider(
            transport=transport
        )
    )

    results = provider.get(
        "test"
    )

    assert len(results) == 1

    assert (
        results[0].symbol
        == "TEST"
    )


def test_provider_handles_direct_list():

    provider = (
        NSEAnnouncementProvider(
            transport=lambda symbol: [
                {
                    "symbol": symbol,
                    "subject": (
                        "Receipt of Order"
                    ),
                    "details": (
                        "Order received."
                    ),
                }
            ]
        )
    )

    results = provider.get(
        "TEST"
    )

    assert len(results) == 1