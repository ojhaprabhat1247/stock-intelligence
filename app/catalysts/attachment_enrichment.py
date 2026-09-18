from __future__ import annotations

from dataclasses import dataclass

from app.catalysts.attachment_fetcher import (
    AttachmentFetchError,
    NSEAttachmentFetcher,
)
from app.catalysts.order_enricher import (
    OrderEnrichment,
    extract_order_enrichment,
)
from app.catalysts.pdf_extractor import (
    PDFExtractionError,
    extract_pdf_text,
)
from app.catalysts.schemas import (
    ClassifiedAnnouncement,
)


ATTACHMENT_ENRICHMENT_VERSION = (
    "attachment-enrichment-v1.3.1"
)


@dataclass(frozen=True)
class AttachmentEnrichmentResult:
    attempted: bool
    succeeded: bool

    order: OrderEnrichment | None = None

    attachment_sha256: str | None = None
    attachment_size_bytes: int | None = None
    attachment_source_url: str | None = None

    pdf_page_count: int | None = None
    pdf_extracted_pages: int | None = None

    error: str | None = None


class AttachmentEnrichmentService:

    def __init__(
        self,
        fetcher: NSEAttachmentFetcher | None = None,
    ) -> None:

        self.fetcher = (
            fetcher
            if fetcher is not None
            else NSEAttachmentFetcher()
        )

    def enrich(
        self,
        item: ClassifiedAnnouncement,
    ) -> AttachmentEnrichmentResult:

        url = item.announcement.attachment_url

        if not url:
            return AttachmentEnrichmentResult(
                attempted=False,
                succeeded=False,
            )

        if item.event_type not in {
            "ORDER_CONTRACT",
            "ORDER_CANCELLATION",
        }:
            return AttachmentEnrichmentResult(
                attempted=False,
                succeeded=False,
            )

        try:
            attachment = self.fetcher.fetch(
                url
            )

            pdf = extract_pdf_text(
                attachment
            )

            order = extract_order_enrichment(
                pdf.text
            )

            return AttachmentEnrichmentResult(
                attempted=True,
                succeeded=True,
                order=order,
                attachment_sha256=(
                    attachment.sha256
                ),
                attachment_size_bytes=(
                    attachment.size_bytes
                ),
                attachment_source_url=(
                    attachment.url
                ),
                pdf_page_count=(
                    pdf.page_count
                ),
                pdf_extracted_pages=(
                    pdf.extracted_pages
                ),
            )

        except (
            AttachmentFetchError,
            PDFExtractionError,
        ) as exc:

            return AttachmentEnrichmentResult(
                attempted=True,
                succeeded=False,
                error=(
                    f"{type(exc).__name__}: "
                    f"{exc}"
                ),
            )

        except Exception as exc:
            return AttachmentEnrichmentResult(
                attempted=True,
                succeeded=False,
                error=(
                    f"{type(exc).__name__}: "
                    f"{exc}"
                ),
            )