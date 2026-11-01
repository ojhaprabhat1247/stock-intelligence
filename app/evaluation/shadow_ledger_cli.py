"""Command-line interface for the Paper & Shadow Testing Prediction Ledger.

Subcommands:
  record    Freeze immutable predictions generated at time T into the ledger
  resolve   Resolve matured pending predictions against the historical market archive
  report    Generate shadow performance, drift, and repeated-failure diagnostics report
  status    Show ledger summary (pending vs. resolved counts, symbols, date range)
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from app.backtesting.models import canonical
from app.historical_data.market_archive import MarketArchive
from app.historical_data.store import ArchiveStore
from .policy import EvaluationPolicy
from .shadow_ledger import (
    ShadowPerformanceReport,
    ShadowPredictionLedger,
)


def _cmd_record(args: argparse.Namespace) -> int:
    ledger = ShadowPredictionLedger(args.ledger_dir)
    data = json.loads(args.predictions_file.read_text(encoding="utf-8"))
    items = data if isinstance(data, list) else data.get("predictions", [])

    recorded_count = 0
    for item in items:
        ledger.record_prediction(
            symbol=item["symbol"],
            evaluation_time=item["evaluation_time"],
            horizon=item.get("horizon", "short_term"),
            model_version=item.get("model_version", "baseline"),
            probabilities=item["probabilities"],
            confidence=item.get("confidence", 70.0),
            anchor_price=item["anchor_price"],
            anchor_session=item["anchor_session"],
            regime=item.get("regime"),
            sector=item.get("sector"),
            experiment_id=item.get("experiment_id"),
            recorded_at=args.recorded_at,
            exchange=args.exchange,
        )
        recorded_count += 1

    print(
        f"shadow_ledger_cli: recorded {recorded_count} prediction(s) into {ledger.predictions_file}",
        file=sys.stderr,
    )
    return 0


def _cmd_resolve(args: argparse.Namespace) -> int:
    ledger = ShadowPredictionLedger(args.ledger_dir)
    store = ArchiveStore(args.archive_root)
    market = MarketArchive(store)

    resolved = ledger.resolve_pending(
        market,
        as_of_date=args.as_of_date,
        benchmark_symbol=args.benchmark,
        bullish_threshold=args.bullish_threshold,
    )
    print(
        f"shadow_ledger_cli: resolved {len(resolved)} prediction(s) as of {args.as_of_date}",
        file=sys.stderr,
    )
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    ledger = ShadowPredictionLedger(args.ledger_dir)
    policy = EvaluationPolicy(min_samples=args.min_samples)
    rep = ledger.evaluate_performance(policy=policy)

    rep_dict = asdict(rep)
    output_str = canonical(rep_dict) + "\n"

    if args.output:
        args.output.write_text(output_str, encoding="utf-8")
        print(f"shadow_ledger_cli: wrote report to {args.output}", file=sys.stderr)
    else:
        print(output_str, end="")

    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    ledger = ShadowPredictionLedger(args.ledger_dir)
    preds = ledger.predictions()
    outs = ledger.outcomes()

    symbols = sorted({p.symbol for p in preds})
    pending = [p for p in preds if p.prediction_id not in {o.prediction_id for o in outs}]

    status = {
        "ledger_directory": str(ledger.directory),
        "total_predictions": len(preds),
        "pending_maturity_count": len(pending),
        "resolved_outcomes_count": len(outs),
        "tracked_symbols_count": len(symbols),
        "tracked_symbols": symbols,
    }
    print(canonical(status))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.evaluation.shadow_ledger_cli",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # Record
    p_rec = subparsers.add_parser("record", help="Freeze predictions at time T into ledger")
    p_rec.add_argument("--predictions-file", required=True, type=Path, help="JSON file containing predictions")
    p_rec.add_argument("--ledger-dir", required=True, type=Path, help="Directory storing shadow ledger")
    p_rec.add_argument("--exchange", default="NSE", help="Exchange (default: NSE)")
    p_rec.add_argument("--recorded-at", default=None, help="Explicit ISO timestamp for deterministic testing")
    p_rec.set_defaults(func=_cmd_record)

    # Resolve
    p_res = subparsers.add_parser("resolve", help="Resolve pending predictions against market archive")
    p_res.add_argument("--ledger-dir", required=True, type=Path, help="Directory storing shadow ledger")
    p_res.add_argument("--archive-root", default=Path("storage/historical_archive"), type=Path, help="Archive root")
    p_res.add_argument("--as-of-date", required=True, help="Resolution date (YYYY-MM-DD)")
    p_res.add_argument("--benchmark", default="^NSEI", help="Benchmark symbol (default: ^NSEI)")
    p_res.add_argument("--bullish-threshold", type=float, default=0.5)
    p_res.set_defaults(func=_cmd_resolve)

    # Report
    p_rep = subparsers.add_parser("report", help="Generate performance and drift report")
    p_rep.add_argument("--ledger-dir", required=True, type=Path, help="Directory storing shadow ledger")
    p_rep.add_argument("--output", type=Path, default=None, help="File to write report")
    p_rep.add_argument("--min-samples", type=int, default=100)
    p_rep.set_defaults(func=_cmd_report)

    # Status
    p_stat = subparsers.add_parser("status", help="Show ledger counts and summary")
    p_stat.add_argument("--ledger-dir", required=True, type=Path, help="Directory storing shadow ledger")
    p_stat.set_defaults(func=_cmd_status)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
