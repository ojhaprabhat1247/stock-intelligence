from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from app.analysis.announcement_catalyst_adapter import (
    announcements_to_catalyst_events,
)
from app.analysis.catalyst_engine import (
    CatalystEvent,
)
from app.catalysts.announcement_classifier import (
    classify_announcement,
    is_results_related,
    is_routine_announcement,
)
from app.catalysts.announcement_deduplicator import (
    deduplicate_announcements,
)
from app.catalysts.announcement_normalizer import (
    normalize_announcement,
)
from app.catalysts.attachment_enrichment import (
    AttachmentEnrichmentService,
    ATTACHMENT_ENRICHMENT_VERSION,
)
from app.catalysts.schemas import (
    ClassifiedAnnouncement,
    RawAnnouncement,
)


ANNOUNCEMENT_SERVICE_VERSION = (
    "announcement-service-v1.3"
)


@dataclass(frozen=True)
class AnnouncementAudit:
    raw_count: int = 0
    malformed_count: int = 0
    excluded_results_count: int = 0
    excluded_routine_count: int = 0
    classified_count: int = 0
    excluded_non_catalyst_count: int = 0

    enrichment_attempted_count: int = 0
    enrichment_success_count: int = 0
    enrichment_failure_count: int = 0
    enrichment_value_found_count: int = 0

    deduplicated_count: int = 0
    catalyst_event_count: int = 0
    pre_enrichment_duplicate_count: int = 0

    def as_dict(
        self,
    ) -> dict[str, int | str]:

        return {
            "pre_enrichment_duplicate_count": self.pre_enrichment_duplicate_count,
            "service_version": (
                ANNOUNCEMENT_SERVICE_VERSION
            ),
            "raw_count": self.raw_count,
            "malformed_count": (
                self.malformed_count
            ),
            "excluded_results_count": (
                self.excluded_results_count
            ),
            "excluded_routine_count": (
                self.excluded_routine_count
            ),
            "classified_count": (
                self.classified_count
            ),
            "excluded_non_catalyst_count": (
                self.excluded_non_catalyst_count
            ),
            "enrichment_attempted_count": (
                self.enrichment_attempted_count
            ),
            "enrichment_success_count": (
                self.enrichment_success_count
            ),
            "enrichment_failure_count": (
                self.enrichment_failure_count
            ),
            "enrichment_value_found_count": (
                self.enrichment_value_found_count
            ),
            "deduplicated_count": (
                self.deduplicated_count
            ),
            "catalyst_event_count": (
                self.catalyst_event_count
            ),
        }


@dataclass(frozen=True)
class AnnouncementProcessingResult:
    announcements: tuple[
        ClassifiedAnnouncement,
        ...
    ]

    events: tuple[
        CatalystEvent,
        ...
    ]

    audit: AnnouncementAudit


class AnnouncementService:

    def __init__(
        self,
        *,
        enrichment_service:
        AttachmentEnrichmentService | None = None,
        enable_attachment_enrichment: bool = False,
    ) -> None:

        self.enable_attachment_enrichment = (
            enable_attachment_enrichment
        )

        self.enrichment_service = (
            enrichment_service
        )
        
        
    def process_with_audit(
        self,
        raw_announcements: Iterable[
            RawAnnouncement
        ],
        *,
        annual_revenue_crore: float | None = None,
    ) -> AnnouncementProcessingResult:

        raw_count = 0
        malformed_count = 0
        excluded_results_count = 0
        excluded_routine_count = 0
        classified_count = 0
        excluded_non_catalyst_count = 0

        enrichment_attempted_count = 0
        enrichment_success_count = 0
        enrichment_failure_count = 0
        enrichment_value_found_count = 0
        pre_enrichment_duplicate_count = 0
        seen_records = set()

        classified: list[
            ClassifiedAnnouncement
        ] = []

        for raw in raw_announcements:

            raw_count += 1

            try:
                normalized = (
                    normalize_announcement(
                        raw
                    )
                )

            except (
                TypeError,
                ValueError,
            ):
                malformed_count += 1
                continue

            # Only identical normalized records are dropped before attachment work.
            # Similar titles or distinct dated/ref/URL disclosures are not equivalent.
            record_key = (
                normalized.announcement_id, normalized.exchange,
                normalized.announcement_time, normalized.title,
                normalized.normalized_text, normalized.attachment_url,
                normalized.category, normalized.subcategory,
            )
            if record_key in seen_records:
                pre_enrichment_duplicate_count += 1
                continue
            seen_records.add(record_key)

            if is_results_related(
                normalized
            ):
                excluded_results_count += 1
                continue

            if is_routine_announcement(
                normalized
            ):
                excluded_routine_count += 1
                continue

            preliminary = (
                classify_announcement(
                    normalized,
                    annual_revenue_crore=(
                        annual_revenue_crore
                    ),
                )
            )

            classified_count += 1

            if not preliminary.metadata.get(
                "catalyst_vote_eligible",
                False,
            ):
                excluded_non_catalyst_count += 1
                continue

            final = preliminary

            should_enrich = (
                self.enable_attachment_enrichment
                and self.enrichment_service
                is not None
                and preliminary.event_type
                in {
                    "ORDER_CONTRACT",
                    "ORDER_CANCELLATION",
                }
                and bool(
                    preliminary
                    .announcement
                    .attachment_url
                )
            )

            if should_enrich:

                enrichment = (
                    self.enrichment_service.enrich(
                        preliminary
                    )
                )

                if enrichment.attempted:
                    enrichment_attempted_count += 1

                if enrichment.succeeded:
                    enrichment_success_count += 1
                elif enrichment.attempted:
                    enrichment_failure_count += 1

                order = enrichment.order

                if (
                    enrichment.succeeded
                    and order is not None
                ):
                    if (
                        order.event_value_crore
                        is not None
                    ):
                        enrichment_value_found_count += 1

                    enrichment_metadata = {
                        "version": (
                            ATTACHMENT_ENRICHMENT_VERSION
                        ),
                        "attempted": True,
                        "succeeded": True,
                        "value_status": (
                            "VALUE_FOUND" if order.event_value_crore is not None
                            else "VALUE_NOT_FOUND"
                        ),
                        "success_means": "PDF_PROCESSED_NOT_VALUE_VERIFIED",
                        "attachment_sha256": (
                            enrichment
                            .attachment_sha256
                        ),
                        "attachment_size_bytes": (
                            enrichment
                            .attachment_size_bytes
                        ),
                        "attachment_source_url": (
                            enrichment
                            .attachment_source_url
                        ),
                        "pdf_page_count": (
                            enrichment
                            .pdf_page_count
                        ),
                        "pdf_extracted_pages": (
                            enrichment
                            .pdf_extracted_pages
                        ),
                        "execution_period": (
                            order.execution_period
                        ),
                        "evidence_text": (
                            order.evidence_text
                        ),
                    }

                    final = classify_announcement(
                        normalized,
                        annual_revenue_crore=(
                            annual_revenue_crore
                        ),
                        enriched_event_value_crore=(
                            order
                            .event_value_crore
                        ),
                        enriched_currency=(
                            order.currency
                        ),
                        enriched_counterparty=(
                            order.counterparty
                        ),
                        enrichment_metadata=(
                            enrichment_metadata
                        ),
                    )

                elif enrichment.attempted:

                    metadata = dict(
                        preliminary.metadata
                    )

                    metadata[
                        "attachment_enrichment"
                    ] = {
                        "version": (
                            ATTACHMENT_ENRICHMENT_VERSION
                        ),
                        "attempted": True,
                        "succeeded": False,
                        "error": enrichment.error,
                    }

                    final = ClassifiedAnnouncement(
                        announcement=(
                            preliminary
                            .announcement
                        ),
                        event_type=(
                            preliminary.event_type
                        ),
                        direction=(
                            preliminary.direction
                        ),
                        materiality=(
                            preliminary.materiality
                        ),
                        confidence=(
                            preliminary.confidence
                        ),
                        classification_evidence=(
                            preliminary
                            .classification_evidence
                        ),
                        event_value=(
                            preliminary.event_value
                        ),
                        currency=(
                            preliminary.currency
                        ),
                        counterparty=(
                            preliminary.counterparty
                        ),
                        metadata=metadata,
                    )

            classified.append(
                final
            )

        deduplicated = (
            deduplicate_announcements(
                classified
            )
        )

        events = (
            announcements_to_catalyst_events(
                deduplicated
            )
        )

        audit = AnnouncementAudit(
            pre_enrichment_duplicate_count=pre_enrichment_duplicate_count,
            raw_count=raw_count,
            malformed_count=malformed_count,
            excluded_results_count=(
                excluded_results_count
            ),
            excluded_routine_count=(
                excluded_routine_count
            ),
            classified_count=(
                classified_count
            ),
            excluded_non_catalyst_count=(
                excluded_non_catalyst_count
            ),
            enrichment_attempted_count=(
                enrichment_attempted_count
            ),
            enrichment_success_count=(
                enrichment_success_count
            ),
            enrichment_failure_count=(
                enrichment_failure_count
            ),
            enrichment_value_found_count=(
                enrichment_value_found_count
            ),
            deduplicated_count=len(
                deduplicated
            ),
            catalyst_event_count=len(
                events
            ),
        )

        return AnnouncementProcessingResult(
            announcements=tuple(
                deduplicated
            ),
            events=tuple(
                events
            ),
            audit=audit,
        )

    def process(
        self,
        raw_announcements: Iterable[
            RawAnnouncement
        ],
        *,
        annual_revenue_crore: float | None = None,
    ) -> list[ClassifiedAnnouncement]:

        return list(
            self.process_with_audit(
                raw_announcements,
                annual_revenue_crore=(
                    annual_revenue_crore
                ),
            ).announcements
        )

    def build_catalyst_events(
        self,
        raw_announcements: Iterable[
            RawAnnouncement
        ],
        *,
        annual_revenue_crore: float | None = None,
    ) -> tuple[
        CatalystEvent,
        ...
    ]:

        return self.process_with_audit(
            raw_announcements,
            annual_revenue_crore=(
                annual_revenue_crore
            ),
        ).events
