"""CLI entry point for the daily operational intelligence pipeline."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from .briefing import DailyExecutiveDigest
from .orchestrator import DailyPipelineConfig, DailyPipelineOrchestrator
from .scheduler import ExchangeScheduleManager


def run_daily_pipeline_cli(args_list: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.daily_pipeline.cli",
        description="Daily operational intelligence pipeline, archive self-healing, and morning order staging.",
    )
    parser.add_argument("--archive", type=Path, default=Path("storage/historical_archive"), help="Path to historical archive root")
    parser.add_argument("--symbols", type=str, default="INFY,RELIANCE,TCS", help="Comma-separated symbols to process")
    parser.add_argument("--benchmark", type=str, default="^NSEI", help="Benchmark symbol (default: ^NSEI)")
    parser.add_argument("--capital", type=float, default=1_000_000.0, help="Portfolio capital in INR (default: 10,00,000)")
    parser.add_argument("--as-of", type=str, help="ISO timestamp to evaluate as of (e.g. 2026-10-30T16:00:00+05:30)")
    parser.add_argument("--no-auto-backfill", action="store_true", help="Disable automated backfill on detected gaps")
    parser.add_argument("--dry-run", action="store_true", help="Dry run without modifying archive or persisting state")
    parser.add_argument("--export-markdown", type=Path, help="Export briefing to markdown file")
    parser.add_argument("--export-json", type=Path, help="Export briefing to JSON file")
    parser.add_argument("--print-markdown", action="store_true", help="Print briefing as Markdown to stdout")
    parser.add_argument("--check-schedule", action="store_true", help="Print exchange calendar schedule and exit")
    parser.add_argument("--no-ensemble", action="store_true", help="Disable multi-horizon alpha ensemble")
    parser.add_argument("--no-optimizer", action="store_true", help="Disable institutional portfolio optimizer")
    parser.add_argument("--optimizer-method", type=str, default="MAX_SHARPE", help="Optimization method (MAX_SHARPE, RISK_PARITY, MIN_VARIANCE)")
    parser.add_argument("--regime", type=str, default=None, help="Explicit market regime override")

    args = parser.parse_args(args_list)

    scheduler = ExchangeScheduleManager(exchange="XNSE")

    if args.check_schedule:
        now = datetime.now(timezone.utc)
        now_ist = scheduler.to_ist(now)
        today = now_ist.date()
        is_today_trading = scheduler.is_trading_day(today)
        is_settled = scheduler.is_settlement_window_open(now)
        time_left = scheduler.time_until_settlement(now)
        prev_sess = scheduler.get_previous_session(today) if not is_today_trading else today
        next_sess = scheduler.get_next_session(prev_sess)

        print("=" * 60)
        print("EXCHANGE SCHEDULE STATUS (NSE / XNSE)")
        print("=" * 60)
        print(f"Current Time (IST) : {now_ist.strftime('%Y-%m-%d %H:%M:%S IST')}")
        print(f"Is Today Trading   : {'YES' if is_today_trading else 'NO (Holiday/Weekend)'}")
        print(f"Active Session     : {prev_sess}")
        print(f"Next Session       : {next_sess}")
        print(f"Settlement Open    : {'YES (Ready for Daily Capture)' if is_settled else 'NO (Market in Session)'}")
        print(f"Time Until Settle  : {str(time_left).split('.')[0]}")
        print("=" * 60)
        return 0

    as_of_dt = datetime.fromisoformat(args.as_of) if args.as_of else None
    symbol_list = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]

    config = DailyPipelineConfig(
        archive_root=args.archive,
        symbols=symbol_list,
        benchmark_symbol=args.benchmark,
        as_of=as_of_dt,
        auto_backfill=not args.no_auto_backfill,
        initial_capital=args.capital,
        dry_run=args.dry_run,
        export_markdown=args.export_markdown,
        export_json=args.export_json,
        use_ensemble=not args.no_ensemble,
        use_optimizer=not args.no_optimizer,
        optimization_method=args.optimizer_method,
        regime_override=args.regime,
    )

    orchestrator = DailyPipelineOrchestrator(config)
    result = orchestrator.run()

    if args.print_markdown:
        print(result.digest.to_markdown())
    else:
        print(result.digest.to_ascii())

    return 0 if result.status in ("SUCCESS", "WARNING") else 1


if __name__ == "__main__":
    sys.exit(run_daily_pipeline_cli())
