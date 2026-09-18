"""Save the public BEL sample and compare PDF text extraction ordering."""
from pathlib import Path
import pymupdf
from app.catalysts.attachment_fetcher import NSEAttachmentFetcher

def main():
    output = Path("real_scan_outputs/bel_attachment_audit")
    output.mkdir(parents=True, exist_ok=True)
    url = "https://nsearchives.nseindia.com/corporate/BEL_17092026164308_Lettersigned.pdf"
    attachment = NSEAttachmentFetcher().fetch(url)
    (output / "filing.pdf").write_bytes(attachment.content)
    with pymupdf.open(stream=attachment.content, filetype="pdf") as doc:
        for index, page in enumerate(doc):
            page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5)).save(
                output / f"page-{index+1}.png")
            for sort in (False, True):
                text = page.get_text("text", sort=sort)
                (output / f"page-{index+1}-sort-{sort}.txt").write_text(text, encoding="utf-8")
                print(index+1, sort, len(text), repr(text[:160]))

if __name__ == "__main__":
    main()
