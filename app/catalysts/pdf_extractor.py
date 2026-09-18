from __future__ import annotations

from dataclasses import dataclass

from app.catalysts.attachment_fetcher import (
    AttachmentDocument,
)


PDF_EXTRACTOR_VERSION = "pdf-text-extractor-v1.3.1"

MAX_PAGES = 25
MAX_TEXT_CHARS = 200_000


class PDFExtractionError(RuntimeError):
    pass


@dataclass(frozen=True)
class ExtractedPDF:
    text: str
    page_count: int
    extracted_pages: int
    text_characters: int
    sha256: str
    source_url: str


def extract_pdf_text(
    document: AttachmentDocument,
    *,
    max_pages: int = MAX_PAGES,
    max_chars: int = MAX_TEXT_CHARS,
) -> ExtractedPDF:

    if max_pages <= 0:
        raise ValueError(
            "max_pages must be positive"
        )

    if max_chars <= 0:
        raise ValueError(
            "max_chars must be positive"
        )

    try:
        import pymupdf
    except ImportError as exc:
        raise PDFExtractionError(
            "PyMuPDF is not installed."
        ) from exc

    try:
        pdf = pymupdf.open(
            stream=document.content,
            filetype="pdf",
        )
    except Exception as exc:
        raise PDFExtractionError(
            f"Unable to open PDF: {exc}"
        ) from exc

    try:
        if pdf.needs_pass:
            raise PDFExtractionError(
                "Encrypted PDF is not supported."
            )

        page_count = pdf.page_count

        if page_count <= 0:
            raise PDFExtractionError(
                "PDF contains no pages."
            )

        limit = min(
            page_count,
            max_pages,
        )

        parts: list[str] = []
        extracted_pages = 0
        total_chars = 0

        for index in range(limit):

            try:
                page = pdf.load_page(index)

                page_text = page.get_text(
                    "text",
                    # NSE bilingual scanned filings can have rotated OCR boxes.
                    # Geometric sorting interleaves words; preserve text-layer order.
                    sort=False,
                )

            except Exception:
                continue

            extracted_pages += 1

            if not page_text:
                continue

            remaining = (
                max_chars - total_chars
            )

            if remaining <= 0:
                break

            page_text = page_text[:remaining]

            parts.append(page_text)

            total_chars += len(page_text)

            if total_chars >= max_chars:
                break

        combined = "\n".join(
            parts
        ).strip()

        if not combined:
            raise PDFExtractionError(
                "PDF contains no extractable text."
            )

        return ExtractedPDF(
            text=combined,
            page_count=page_count,
            extracted_pages=extracted_pages,
            text_characters=len(combined),
            sha256=document.sha256,
            source_url=document.url,
        )

    finally:
        pdf.close()
