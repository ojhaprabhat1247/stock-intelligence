from __future__ import annotations

from dataclasses import dataclass
from typing import Any


ANNUAL_REVENUE_ADAPTER_VERSION = (
    "annual-revenue-adapter-v1.0"
)


@dataclass(frozen=True)
class AnnualRevenueEvidence:
    available: bool
    revenue_crore: float | None = None
    period: str | None = None
    source: str | None = None
    source_timestamp: Any | None = None


def latest_annual_revenue(
    history: Any,
) -> AnnualRevenueEvidence:

    if history is None:
        return AnnualRevenueEvidence(
            available=False
        )

    annual = getattr(
        history,
        "annual",
        (),
    )

    for period in reversed(
        tuple(annual)
    ):
        revenue = getattr(
            period,
            "revenue",
            None,
        )

        if (
            isinstance(
                revenue,
                (int, float),
            )
            and not isinstance(
                revenue,
                bool,
            )
            and revenue > 0
        ):
            return AnnualRevenueEvidence(
                available=True,
                revenue_crore=float(
                    revenue
                ),
                period=str(
                    getattr(
                        period,
                        "period",
                        "",
                    )
                    or ""
                ),
                source=getattr(
                    history,
                    "source",
                    None,
                ),
                source_timestamp=getattr(
                    history,
                    "source_timestamp",
                    None,
                ),
            )

    return AnnualRevenueEvidence(
        available=False,
        source=getattr(
            history,
            "source",
            None,
        ),
        source_timestamp=getattr(
            history,
            "source_timestamp",
            None,
        ),
    )