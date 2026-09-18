"""Read-only official-data validation of the same unified service used by scans."""
import argparse
import json
from pathlib import Path
from datetime import datetime, timezone

from app.analysis.unified_catalyst import UnifiedCatalystService
from app.catalysts.announcement_service import AnnouncementService
from app.catalysts.attachment_enrichment import AttachmentEnrichmentService
from app.catalysts.providers.nse_announcements import NSEAnnouncementProvider
from app.catalysts.providers.nse_transport import NSEAnnouncementTransport
from app.fundamentals.fundamental_service import FundamentalService
from app.fundamentals.annual_revenue import latest_annual_revenue
from dataclasses import asdict


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("symbols", nargs="+", default=["BEL", "RELIANCE"])
    args = parser.parse_args()
    fundamentals = FundamentalService()
    service = UnifiedCatalystService(
        NSEAnnouncementProvider(transport=NSEAnnouncementTransport()),
        AnnouncementService(enrichment_service=AttachmentEnrichmentService(),
                            enable_attachment_enrichment=True))
    output = Path("real_scan_outputs/unified")
    output.mkdir(parents=True, exist_ok=True)
    for symbol in args.symbols:
        fundamental = fundamentals.get(symbol)
        result = service.analyze(symbol, fundamental.history)
        report = {"symbol": symbol, "validated_at": datetime.now(timezone.utc).isoformat(),
                  "fundamental_status": fundamental.status,
                  "annual_revenue": asdict(latest_annual_revenue(fundamental.history)),
                  "catalyst": result.as_decision_evidence()}
        path = output / f"{symbol}.json"
        path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        print(json.dumps({"symbol": symbol, "path": str(path), "score": result.score,
                          "confidence": result.confidence,
                          "sources": result.metadata["provider_states"]}, default=str))


if __name__ == "__main__":
    main()
