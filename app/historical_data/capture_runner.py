"""Daily bar capture job: python -m app.historical_data.capture_runner --symbols RELIANCE,TCS,INFY --benchmarks ^NSEI

Safe to call from cron/Task Scheduler at any time: the job resolves the only capturable session
itself and exits non-zero without archiving anything when that session is not capturable.
Exit codes: 0 completed, 1 partial, 2 blocked.
"""
import argparse
from datetime import timedelta
import json
import math
import sys

from .daily_bar_capture import (DEFAULT_BENCHMARKS, MIN_VERIFIED_SETTLEMENT_DELAY, CaptureReason, CaptureUnavailable,
                                DailyBarCapture, MarketDataProviderAdapter, receipt_path)
from .store import ArchiveStore

DEFAULT_ROOT = "storage/historical_archive"


class UnavailableProvider:
    def __init__(self, name):
        self.name = name

    def preflight(self):
        raise CaptureUnavailable(CaptureReason.PROVIDER_UNAVAILABLE, systemic=True)

    def fetch(self, *args):
        raise CaptureUnavailable(CaptureReason.PROVIDER_UNAVAILABLE, systemic=True)


def adapter(name, benchmarks):
    from app.data.providers.factory import get_market_data_provider
    name = name.strip().upper()
    try:
        return MarketDataProviderAdapter(get_market_data_provider(name), name=name, benchmarks=benchmarks)
    except Exception:
        return UnavailableProvider(name)


def settlement_minutes(value):
    minimum = MIN_VERIFIED_SETTLEMENT_DELAY.total_seconds() / 60
    try:
        minutes = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a number") from None
    if not math.isfinite(minutes) or minutes < minimum:
        raise argparse.ArgumentTypeError(f"must be a finite number of minutes >= {minimum:g}")
    return minutes


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Capture the latest completed daily session into the archive.")
    parser.add_argument("--symbols", default="", help="Comma-separated exchange symbols, e.g. RELIANCE,TCS")
    parser.add_argument("--symbols-file", help="File with one symbol per line")
    parser.add_argument("--benchmarks", default="", help="Comma-separated mapped index tickers, e.g. ^NSEI")
    parser.add_argument("--provider", default="YAHOO", help="Primary provider whose observation is archived")
    parser.add_argument("--verify-provider", action="append", default=[], help="Corroborating provider(s)")
    parser.add_argument("--require-corroboration", action="store_true")
    parser.add_argument("--exchange", default="NSE")
    parser.add_argument("--archive-root", default=DEFAULT_ROOT)
    parser.add_argument("--session-date", help="Must equal the latest completed session; default resolves it")
    parser.add_argument("--revision", type=int, default=1, help="Explicit provider revision number for a new vintage")
    parser.add_argument("--settlement-minutes", type=settlement_minutes,
                        default=MIN_VERIFIED_SETTLEMENT_DELAY.total_seconds() / 60,
                        help="Delay after the verified close before capture; may only be raised above the 60 minute minimum")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    symbols = [s for s in args.symbols.split(",") if s.strip()]
    if args.symbols_file:
        with open(args.symbols_file, encoding="utf-8") as handle:
            symbols += [line.strip() for line in handle if line.strip() and not line.startswith("#")]
    benchmarks = [s.strip().upper() for s in args.benchmarks.split(",") if s.strip()]
    if not symbols and not benchmarks:
        raise SystemExit("No symbols requested")
    mapped = DEFAULT_BENCHMARKS | set(benchmarks)
    providers = [adapter(args.provider, mapped)] + [adapter(name, mapped) for name in args.verify_provider]
    store = ArchiveStore(args.archive_root)
    receipt = DailyBarCapture(store, providers, exchange=args.exchange,
        settlement_delay=timedelta(minutes=args.settlement_minutes),
        require_corroboration=args.require_corroboration).run(symbols + benchmarks,
            session_date=args.session_date, revision=args.revision)
    print(json.dumps({"run_id": receipt.run_id, "session_date": receipt.session_date, "status": receipt.status,
        "systemic_reasons": receipt.systemic_reasons, "counts": receipt.counts,
        "results": {r.symbol: [r.outcome.value, r.reason] for r in receipt.results},
        "receipt": str(receipt_path(store.root, receipt))}, indent=2))
    return {"COMPLETED": 0, "PARTIAL": 1}.get(receipt.status, 2)


if __name__ == "__main__":
    sys.exit(main())
