from __future__ import annotations

import json

from app.catalysts.providers.nse_announcements import (
    NSEAnnouncementProvider,
)
from app.catalysts.providers.nse_transport import (
    NSEAnnouncementTransport,
)


ORDER_WORDS = (
    "order",
    "contract",
    "award",
    "project",
    "tender",
    "work order",
    "letter of award",
    "loa",
)


def main() -> None:

    symbol = "BEL"

    transport = NSEAnnouncementTransport(
        timeout=15.0,
        retries=2,
        lookback_days=90,
    )

    provider = NSEAnnouncementProvider(
        transport=transport,
    )

    announcements = provider.get(symbol)

    output = []

    for item in announcements:

        raw = item.raw_metadata.get(
            "raw_record",
            {},
        )

        searchable = " ".join(
            str(value)
            for value in raw.values()
            if value is not None
        ).lower()

        output.append(
            {
                "title": item.title,
                "description": item.description,
                "category": item.category,
                "subcategory": item.subcategory,
                "announcement_time": (
                    item.announcement_time
                ),
                "exchange_reference": (
                    item.exchange_reference
                ),
                "attachment_url": (
                    item.attachment_url
                ),
                "order_keyword_found": any(
                    word in searchable
                    for word in ORDER_WORDS
                ),
                "raw_record": raw,
            }
        )

    print(
        json.dumps(
            {
                "symbol": symbol,
                "announcement_count": len(
                    announcements
                ),
                "announcements": output,
            },
            indent=2,
            default=str,
        )
    )


if __name__ == "__main__":
    main()