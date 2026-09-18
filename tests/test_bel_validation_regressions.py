from datetime import datetime, timezone

from app.catalysts.providers.nse_announcements import _timestamp
from app.analysis.catalyst_engine import CatalystEvent, analyze_catalysts
from app.catalysts.order_enricher import extract_order_enrichment
from dataclasses import replace
from app.catalysts.schemas import RawAnnouncement
from app.catalysts.announcement_normalizer import normalize_announcement
from app.catalysts.announcement_classifier import classify_announcement
from app.catalysts.announcement_deduplicator import deduplicate_announcements
from app.catalysts.announcement_service import AnnouncementService
from app.catalysts.attachment_enrichment import AttachmentEnrichmentResult
from app.catalysts.order_enricher import OrderEnrichment


def test_nse_broadcast_is_converted_from_ist_to_utc():
    assert _timestamp("17-Sep-2026 16:43:18") == datetime(
        2026, 9, 17, 11, 13, 18, tzinfo=timezone.utc
    )


def test_explicit_timestamp_offset_is_preserved():
    assert _timestamp("2026-09-17T11:13:18+00:00") == _timestamp(
        "2026-09-17T16:43:18+05:30"
    )


def test_repeated_modest_evidence_does_not_become_certain():
    now = datetime(2026, 9, 19, tzinfo=timezone.utc)
    events = [CatalystEvent(
        event_id=str(i), event_type="CONTRACT_WIN", direction="POSITIVE",
        materiality=55, confidence=72, published_at=now,
        source="NSE_OFFICIAL_ANNOUNCEMENT", title="Order received",
    ) for i in range(6)]
    result = analyze_catalysts(events, now=now)
    assert result.confidence <= 72
    assert result.metadata["prediction_probability"] is None


def test_bel_order_amount_with_line_breaks():
    result = extract_order_enrichment(
        "BEL receives orders worth Rs.648 Crore\n"
        "Bharat Electronics Limited has secured additional orders worth "
        "Rs.648 Crore since the last disclosure on 26th August 2026."
    )
    assert result.event_value_crore == 648
    assert result.evidence_text


def test_generic_same_day_titles_with_distinct_attachment_values_survive():
    raw = RawAnnouncement(
        symbol="BEL", exchange="NSE", title="Bagging/Receiving of orders/contracts",
        announcement_time=datetime(2026, 9, 17, tzinfo=timezone.utc),
        exchange_reference="1",
    )
    first = classify_announcement(normalize_announcement(raw),
                                  enriched_event_value_crore=648)
    second = classify_announcement(normalize_announcement(
        replace(raw, exchange_reference="2")), enriched_event_value_crore=730)
    assert len(deduplicate_announcements([first, second])) == 2


def test_processed_pdf_without_amount_is_explicitly_marked():
    class NoAmountEnricher:
        def enrich(self, item):
            return AttachmentEnrichmentResult(
                attempted=True, succeeded=True, order=OrderEnrichment())
    result = AnnouncementService(
        enrichment_service=NoAmountEnricher(), enable_attachment_enrichment=True
    ).process_with_audit([RawAnnouncement(
        symbol="BEL", exchange="NSE", title="Bagging/Receiving of orders/contracts",
        attachment_url="https://nsearchives.nseindia.com/example.pdf",
    )])
    metadata = result.announcements[0].metadata["attachment_enrichment"]
    assert metadata["value_status"] == "VALUE_NOT_FOUND"
    assert result.audit.enrichment_value_found_count == 0


def test_pdf_extractor_preserves_content_order(monkeypatch):
    import pymupdf
    from app.catalysts.pdf_extractor import extract_pdf_text
    from app.catalysts.attachment_fetcher import AttachmentDocument
    class Page:
        def get_text(self, mode, *, sort):
            assert sort is False
            return "BEL receives orders worth Rs.648 Crore"
    class Document:
        needs_pass = False
        page_count = 1
        def load_page(self, index):
            return Page()
        def close(self):
            pass
    monkeypatch.setattr(pymupdf, "open", lambda **kwargs: Document())
    result = extract_pdf_text(AttachmentDocument(
        url="https://nsearchives.nseindia.com/example.pdf", content=b"pdf",
        sha256="test", content_type="application/pdf", size_bytes=3))
    assert extract_order_enrichment(result.text).event_value_crore == 648
