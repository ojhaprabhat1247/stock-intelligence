"""Small real forward-capture validation: Yahoo primary, Angel One as optional verifier.

Writes daily_bar_capture_real_validation.json. Never prints or stores credentials.
"""
from datetime import datetime, timezone
import json

from app.data.market_clock import get_market_session
from app.historical_data.capture_runner import DEFAULT_ROOT, adapter
from app.historical_data.daily_bar_capture import DEFAULT_BENCHMARKS, DailyBarCapture, receipt_path
from app.historical_data.store import ArchiveStore

SYMBOLS = ["RELIANCE", "TCS", "INFY", "^NSEI"]


def summary(store, receipt):
    return {"run_id": receipt.run_id, "status": receipt.status, "session_date": receipt.session_date,
            "session_close": receipt.session_close, "started_at": receipt.started_at,
            "finished_at": receipt.finished_at, "primary_provider": receipt.primary_provider,
            "verifying_providers": receipt.verifying_providers, "systemic_reasons": receipt.systemic_reasons,
            "counts": receipt.counts, "receipt": str(receipt_path(store.root, receipt)),
            "results": [{k: getattr(r, k) for k in ("symbol", "outcome", "reason", "provider_symbol", "event_time",
                         "provider_raw_timestamp", "fetch_started_at", "observed_at", "available_at", "open", "high",
                         "low", "close", "volume", "verification_status", "version", "record_hash", "warnings")}
                        for r in receipt.results]}


def main():
    now = datetime.now(timezone.utc)
    store = ArchiveStore(DEFAULT_ROOT)
    providers = lambda: [adapter("YAHOO", DEFAULT_BENCHMARKS), adapter("ANGEL_ONE", DEFAULT_BENCHMARKS)]
    first = DailyBarCapture(store, providers()).run(SYMBOLS)
    rerun = DailyBarCapture(store, providers()).run(SYMBOLS)
    old = DailyBarCapture(store, providers()).run(SYMBOLS, session_date="2026-10-01")
    report = {"validated_at": now.isoformat(), "exchange": "NSE",
              "local_exchange_time": now.astimezone(__import__("zoneinfo").ZoneInfo("Asia/Kolkata")).isoformat(),
              "market_session_at_validation": get_market_session(now),
              "first_run": summary(store, first), "rerun": summary(store, rerun),
              "old_session_request": summary(store, old),
              "archive_verify_counts": store.verify(),
              "archive_manifest": store.manifests()[-1].to_dict() if store.manifests() else None}
    with open("daily_bar_capture_real_validation.json", "w", encoding="utf-8") as out:
        json.dump(report, out, indent=2, default=str)
        out.write("\n")
    print(json.dumps({k: report[k] for k in ("local_exchange_time", "market_session_at_validation")}, default=str))
    for name in ("first_run", "rerun", "old_session_request"):
        part = report[name]
        print(name, part["status"], part["session_date"], part["systemic_reasons"], part["counts"],
              [(r["symbol"], r["outcome"], r["reason"]) for r in part["results"]])


if __name__ == "__main__":
    main()
