"""Small real validation of the historical archive (network required).

Yahoo bars/actions are current downloads: CURRENT_ONLY_UNVERIFIED. NSE
integrated filings carry exchange broadcast/creation/revision clocks and are
archived as VERIFIED_POINT_IN_TIME revisions only when those clocks exist.
No universe or sector history is ingested: no historical source is available,
and current configuration is never backdated.
"""
import argparse
from collections import Counter
from dataclasses import fields
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from app.fundamentals.providers.nse_ixbrl import parse_nse_ixbrl
from app.fundamentals.providers.nse_official import NSEOfficialPayloadFetcher
from app.fundamentals.providers.nse_transport import NSEIntegratedFilingTransport
from app.historical_data import ArchiveStore, CorporateActionEvent, HistoricalFundamentalRevision, VerificationStatus
from app.historical_data.backtesting_adapter import archive_status
from app.historical_data.corporate_actions import CorporateActionLedger
from app.historical_data.fundamental_archive import FundamentalArchive
from app.historical_data.market_archive import MarketArchive, bars_from_current_download
from app.historical_data.models import EPS_METADATA_FIELDS, FINANCIAL_VALUE_FIELDS, Reason

NSE_SOURCE = "NSE_INTEGRATED_FILING"
YAHOO_SOURCE = "YAHOO_FINANCE_CURRENT"
IST = ZoneInfo("Asia/Kolkata")


def nse_clock(value):
    if value in (None, "", "-"):
        return None
    return datetime.strptime(value, "%d-%b-%Y %H:%M:%S").replace(tzinfo=IST).astimezone(timezone.utc)


def revisions_from_filing(symbol, record, html, retrieved_at):
    filing = parse_nse_ixbrl(html, record.xbrl_url)
    raw = record.raw
    available = NSEOfficialPayloadFetcher._publication_time(raw)
    published, revised = nse_clock(raw.get("broadcast_Date")), nse_clock(raw.get("revised_Date"))
    verified = available is not None and published is not None and filing.symbol == symbol
    status = VerificationStatus.VERIFIED_POINT_IN_TIME if verified else VerificationStatus.UNVERIFIED
    source_id = record.xbrl_url.rstrip("/").rsplit("/", 1)[-1]
    result = []
    for period_type, period in (("QUARTERLY", filing.quarterly), ("ANNUAL", filing.annual)):
        if period is None:
            continue
        meta = dict(period.metadata)
        values = {f: getattr(period, f) for f in FINANCIAL_VALUE_FIELDS
                  if f in {x.name for x in fields(period)} and getattr(period, f) is not None}
        result.append(HistoricalFundamentalRevision(
            filing.symbol, "NSE", NSE_SOURCE, period.period, period_type, str(meta.get("period_start")),
            str(meta.get("period_end")), f"{source_id}:{period_type}", "REVISED" if revised else "ORIGINAL",
            str(meta.get("reporting_basis") or filing.nature), meta.get("currency") or "INR", record.xbrl_url,
            values, status, availability_basis="NSE_EXCHANGE_DISCLOSURE" if verified else "UNVERIFIED",
            published_at=published, revised_at=revised, observed_at=available if verified else None,
            available_at=available if verified else None,
            eps_metadata_json={k: meta[k] for k in EPS_METADATA_FIELDS if k in meta},
            source_record_id=source_id, source_content_hash=sha256(html.encode("utf-8")).hexdigest(),
            provenance_json={"verification_basis": "NSE_BROADCAST_CREATION_REVISION_CLOCKS" if verified else None,
                             "retrieved_at": retrieved_at.isoformat(), "qe_Date": raw.get("qe_Date"),
                             "clock_fields": {k: raw.get(k) for k in ("broadcast_Date", "creation_Date", "revised_Date")}},
            warnings=("FILING_DOCUMENT_RETRIEVED_AFTER_PUBLICATION",)))
    return result


def yahoo_actions(symbol, ticker, actions):
    events = []
    for day, row in actions.iterrows():
        for column, action_type in (("Stock Splits", "SPLIT"), ("Dividends", "DIVIDEND")):
            value = float(row.get(column, 0) or 0)
            if not value:
                continue
            split = action_type == "SPLIT"
            events.append(CorporateActionEvent(symbol, "NSE", YAHOO_SOURCE, f"yahoo:{action_type}:{day.date()}",
                action_type, day.date().isoformat(), VerificationStatus.CURRENT_ONLY_UNVERIFIED,
                ratio_from=1. if split else None, ratio_to=value if split else None,
                details_json={} if split else {"amount_per_share": value},
                provenance_json={"acquisition": "CURRENT_PROVIDER_DOWNLOAD", "ticker": ticker},
                warnings=("ANNOUNCEMENT_TIME_UNKNOWN",)))
    return events


def summarize(result):
    m = result.manifest
    return {"archive_id": m.archive_id, "content_version": m.content_version, "record_type": m.record_type,
            "source": m.source, "date_range": m.date_range, "symbol_count": m.symbol_count,
            "accepted": m.accepted_count, "duplicates": m.duplicate_count, "rejected": m.rejected_count,
            "rejection_reasons": m.rejection_reasons, "verification_counts": m.verification_counts,
            "verification_status": m.verification_status, "point_in_time_guarantee": m.point_in_time_guarantee}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbols", nargs="+", default=["RELIANCE", "TCS"])
    parser.add_argument("--root", type=Path, default=Path("storage/historical_archive_validation"))
    parser.add_argument("--max-filings", type=int, default=8)
    parser.add_argument("--output", type=Path, default=Path("historical_archive_real_validation.json"))
    args = parser.parse_args()
    import yfinance as yf
    now = datetime.now(timezone.utc)
    store = ArchiveStore(args.root)
    report = {"generated_at": now.isoformat(), "symbols": args.symbols, "manifests": [], "errors": []}
    totals = Counter()
    market, ledger, fundamentals = MarketArchive(store), CorporateActionLedger(store), FundamentalArchive(store)
    for symbol in args.symbols:
        ticker = symbol + ".NS"
        try:
            frame = yf.download(ticker, period="10d", interval="1d", auto_adjust=False, progress=False, multi_level_index=False)
            result = market.ingest(bars_from_current_download(symbol, frame, exchange="NSE", source=YAHOO_SOURCE),
                                   source=YAHOO_SOURCE, now=now)
            report["manifests"].append(summarize(result))
            result = ledger.ingest(yahoo_actions(symbol, ticker, yf.Ticker(ticker).actions), source=YAHOO_SOURCE, now=now)
            report["manifests"].append(summarize(result))
        except Exception as error:
            report["errors"].append(f"{ticker}: {type(error).__name__}: {error}")
        try:
            transport = NSEIntegratedFilingTransport()
            records, rejected_parse = [], []
            for record in transport.list_financial_filings(symbol, size=max(20, args.max_filings))[:args.max_filings]:
                try:
                    records += revisions_from_filing(symbol, record, transport.fetch_xbrl_html(record.xbrl_url), now)
                except Exception as error:
                    rejected_parse.append(f"{record.xbrl_url}: {type(error).__name__}")
            result = fundamentals.ingest(records, source=NSE_SOURCE, now=now)
            entry = summarize(result)
            entry["parse_failures"] = rejected_parse
            report["manifests"].append(entry)
        except Exception as error:
            report["errors"].append(f"NSE {symbol}: {type(error).__name__}: {error}")
    for entry in report["manifests"]:
        for status, count in entry["verification_counts"].items():
            totals[status] += count
        totals["REJECTED"] += entry["rejected"] + len(entry.get("parse_failures", ()))
    report["classification_totals"] = dict(sorted(totals.items()))
    report["archive_status_now"] = archive_status(store, args.symbols, now, universe_id="NIFTY_TOTAL_MARKET")
    report["universe"] = {"status": Reason.MEMBERSHIP_REQUIRED,
                          "note": "No historical membership source; current Angel master is never backdated."}
    report["sector"] = {"status": Reason.SECTOR_UNAVAILABLE,
                        "note": "No historical classification source; current sector configuration is never backdated."}
    report["store_verification"] = store.verify()
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report["classification_totals"], indent=2))
    print(json.dumps(report["errors"], indent=2))


if __name__ == "__main__":
    main()
