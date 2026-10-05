"""Daily bar capture job: python -m app.historical_data.capture_runner --symbols RELIANCE,TCS,INFY --benchmarks ^NSEI

Safe to call from cron/Task Scheduler at any time: the job resolves the only capturable session
itself and exits non-zero without archiving anything when that session is not capturable.
Runs hold the archive-root lock (capture_lock) for the whole capture, so scheduled runs never
write concurrently, and the full archive is verified before anything is captured.
Exit codes: 0 completed (archived or safe duplicate), 1 partial/retry-worthy,
2 blocked (policy, systemic, config, CAPTURE_ALREADY_RUNNING), 3 archive corruption or lock ambiguity.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import sys

from app.backtesting.models import canonical
from .capture_lock import ALREADY_RUNNING, ArchiveLock, CaptureLockError
from .daily_bar_capture import (DEFAULT_BENCHMARKS, MIN_VERIFIED_SETTLEMENT_DELAY, CaptureReason, CaptureUnavailable,
                                DailyBarCapture, MarketDataProviderAdapter, receipt_path)
from .models import SYMBOL_PATTERN
from .store import ArchiveCorruptionError, ArchiveStore

DEFAULT_ROOT = "storage/historical_archive"
EXIT_COMPLETED, EXIT_PARTIAL, EXIT_BLOCKED, EXIT_CORRUPT = 0, 1, 2, 3


class ConfigError(ValueError):
    pass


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


def load_symbols_file(path):
    """Sorted unique stock symbols, one per line; '#' starts a comment. Benchmarks stay explicit (--benchmarks)."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        raise ConfigError("symbols file unreadable") from None
    symbols = set()
    for number, line in enumerate(text.splitlines(), 1):
        value = line.split("#", 1)[0].strip().upper()
        if not value:
            continue
        if value.startswith("^"):
            raise ConfigError(f"symbols file line {number}: benchmarks must be passed with --benchmarks")
        if not SYMBOL_PATTERN.fullmatch(value):
            raise ConfigError(f"symbols file line {number}: invalid symbol")
        symbols.add(value)
    if not symbols:
        raise ConfigError("symbols file contains no symbols")
    return sorted(symbols)


def requested_symbols(args):
    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    if args.symbols_file:
        symbols += load_symbols_file(args.symbols_file)
    benchmarks = [s.strip().upper() for s in args.benchmarks.split(",") if s.strip()]
    if not symbols and not benchmarks:
        raise ConfigError("No symbols requested")
    return symbols, benchmarks


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Capture the latest completed daily session into the archive.")
    parser.add_argument("--symbols", default="", help="Comma-separated exchange symbols, e.g. RELIANCE,TCS")
    parser.add_argument("--symbols-file", help="File with one symbol per line ('#' comments allowed)")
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
    parser.add_argument("--ops-log", help="Append one JSON line per invocation (no provider payloads or secrets)")
    return parser.parse_args(argv)


def exit_code(receipt):
    if CaptureReason.ARCHIVE_CORRUPT in receipt.systemic_reasons:
        return EXIT_CORRUPT
    return {"COMPLETED": EXIT_COMPLETED, "PARTIAL": EXIT_PARTIAL}.get(receipt.status, EXIT_BLOCKED)


def capture(args, symbols, benchmarks):
    store = ArchiveStore(args.archive_root)
    try:
        store.verify()
    except ArchiveCorruptionError:
        return {"outcome": "ARCHIVE_CORRUPT", "systemic_reasons": [CaptureReason.ARCHIVE_CORRUPT]}, EXIT_CORRUPT
    mapped = DEFAULT_BENCHMARKS | set(benchmarks)
    providers = [adapter(args.provider, mapped)] + [adapter(name, mapped) for name in args.verify_provider]
    receipt = DailyBarCapture(store, providers, exchange=args.exchange,
        settlement_delay=timedelta(minutes=args.settlement_minutes),
        require_corroboration=args.require_corroboration).run(symbols + benchmarks,
            session_date=args.session_date, revision=args.revision)
    return {"outcome": receipt.status, "run_id": receipt.run_id, "session_date": receipt.session_date,
            "status": receipt.status, "systemic_reasons": list(receipt.systemic_reasons), "counts": receipt.counts,
            "results": {r.symbol: [r.outcome.value, r.reason] for r in receipt.results},
            "provider_failures": receipt.provider_failures,
            "receipt": str(receipt_path(store.root, receipt))}, exit_code(receipt)


def append_ops_log(path, summary):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(canonical(summary) + "\n")


def main(argv=None):
    args = parse_args(argv)
    started = datetime.now(timezone.utc)
    summary = {"event": "daily_bar_capture", "started_at": started.isoformat(),
               "archive_root": str(args.archive_root), "provider": args.provider.strip().upper(),
               "verify_providers": [p.strip().upper() for p in args.verify_provider]}
    try:
        symbols, benchmarks = requested_symbols(args)
        with ArchiveLock(args.archive_root, purpose=f"daily-bar-capture:{args.exchange.strip().upper()}") as lock:
            result, code = capture(args, symbols, benchmarks)
            summary.update(result)
            summary["recovered_stale_lock"] = lock.recovered_stale["lock_id"] if lock.recovered_stale else None
    except ConfigError as error:
        summary.update(outcome="CONFIG_INVALID", systemic_reasons=["CONFIG_INVALID"], detail=str(error))
        code = EXIT_BLOCKED
    except CaptureLockError as error:
        holder = {k: error.holder.get(k) for k in ("pid", "hostname", "started_at", "purpose")} if error.holder else None
        summary.update(outcome=error.reason, systemic_reasons=[error.reason], detail=error.detail, lock_holder=holder)
        code = EXIT_BLOCKED if error.reason == ALREADY_RUNNING else EXIT_CORRUPT
    except Exception as error:
        # Exception text may echo provider payloads or credentials: record the type only.
        summary.update(outcome=CaptureReason.INTERNAL_ERROR,
                       systemic_reasons=[f"{CaptureReason.INTERNAL_ERROR}:{type(error).__name__}"])
        code = EXIT_BLOCKED
    summary.update(finished_at=datetime.now(timezone.utc).isoformat(), exit_code=code)
    if args.ops_log:
        append_ops_log(args.ops_log, summary)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
