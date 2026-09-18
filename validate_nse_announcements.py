from __future__ import annotations

import argparse
import json

from app.analysis.catalyst_engine import (
    analyze_catalysts,
)
from app.catalysts.announcement_service import (
    AnnouncementService,
)
from app.catalysts.providers.nse_announcements import (
    NSEAnnouncementProvider,
)
from app.catalysts.providers.nse_transport import (
    NSEAnnouncementTransport,
)
from app.fundamentals.annual_revenue import (
    latest_annual_revenue,
)
from app.fundamentals.fundamental_service import (
    FundamentalService,
)

from app.catalysts.attachment_enrichment import (
    AttachmentEnrichmentService,
)


def main() -> None:

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "symbol",
        nargs="?",
        default="BEL",
    )

    args = parser.parse_args()

    symbol = (
        args.symbol
        .strip()
        .upper()
    )

    fundamental_service = (
        FundamentalService()
    )

    fundamental_result = (
        fundamental_service.get(
            symbol
        )
    )

    revenue = latest_annual_revenue(
        fundamental_result.history
    )

    transport = NSEAnnouncementTransport(
        timeout=15.0,
        retries=2,
        lookback_days=90,
    )

    provider = NSEAnnouncementProvider(
        transport=transport,
    )

    service = AnnouncementService(
        enrichment_service=(
            AttachmentEnrichmentService()
        ),
        enable_attachment_enrichment=True,
    )

    raw_announcements = provider.get(
        symbol
    )

    processing = (
        service.process_with_audit(
            raw_announcements,
            annual_revenue_crore=(
                revenue.revenue_crore
            ),
        )
    )

    events = list(
        processing.events
    )

    catalyst = analyze_catalysts(
        events
    )

    output = {
        "symbol": symbol,

        "annual_revenue": {
            "available": (
                revenue.available
            ),
            "revenue_crore": (
                revenue.revenue_crore
            ),
            "period": revenue.period,
            "source": revenue.source,
            "source_timestamp": (
                revenue.source_timestamp
            ),
        },

        "provider_raw_count": len(
            raw_announcements
        ),

        "processing_audit": (
            processing.audit.as_dict()
        ),

        "eligible_announcements": [
            {
                "announcement_id": (
                    item.announcement
                    .announcement_id
                ),
                "title": (
                    item.announcement.title
                ),
                "exchange": (
                    item.announcement.exchange
                ),
                "exchange_reference": (
                    item.announcement
                    .exchange_reference
                ),
                "attachment_url": (
                    item.announcement
                    .attachment_url
                ),
                "event_type": (
                    item.event_type
                ),
                "direction": (
                    item.direction
                ),
                "materiality": (
                    item.materiality
                ),
                "confidence": (
                    item.confidence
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
                "published_at": (
                    item.announcement
                    .announcement_time
                ),
                "classification_evidence": (
                    item
                    .classification_evidence
                ),
                "metadata": (
                    item.metadata
                ),
            }
            for item
            in processing.announcements
        ],

        "events": [
            {
                "event_id": event.event_id,
                "event_type": event.event_type,
                "direction": event.direction,
                "materiality": event.materiality,
                "confidence": event.confidence,
                "published_at": event.published_at,
                "source": event.source,
                "title": event.title,
                "metadata": event.metadata,
            }
            for event in events
        ],

        "catalyst": (
            catalyst
            .as_decision_evidence()
        ),
    }

    print(
        json.dumps(
            output,
            indent=2,
            default=str,
        )
    )


if __name__ == "__main__":
    main()