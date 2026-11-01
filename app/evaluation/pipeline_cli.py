"""Continuous Learning & Research Pipeline CLI.

Provides unified command-line entry points for running continuous research,
diagnostics, candidate experiment evaluation, governance synchronization,
and forward shadow tracking.

Commands:
  run      Execute end-to-end continuous learning & evaluation pipeline
  status   Print quick terminal health audit of all research subsystems
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

from app.backtesting.models import canonical
from .pipeline import (
    PipelineConfig,
    ResearchPipeline,
)


def run_command(args: argparse.Namespace) -> int:
    config = PipelineConfig(
        archive_root=args.archive,
        run_directory=args.run_directory,
        shadow_ledger_dir=args.shadow_ledger,
        governance_dir=args.governance,
        split_file=args.split_file,
        output_dir=args.output_dir,
        symbols=args.symbols.split(",") if args.symbols else None,
        exchange=args.exchange,
        as_of=datetime.fromisoformat(args.as_of) if args.as_of else None,
        horizon=args.horizon,
        target_class=args.target,
        auto_propose_experiments=not args.no_experiments,
        drift_threshold=args.drift_threshold,
        max_acceptable_brier=args.brier_threshold,
        generated_at=args.generated_at,
    )

    pipeline = ResearchPipeline(config)
    summary = pipeline.execute()

    print("=" * 80)
    print("STOCK INTELLIGENCE — CONTINUOUS RESEARCH PIPELINE EXECUTION")
    print(f"Executed At: {summary.executed_at} | Overall Status: {summary.overall_status}")
    print("=" * 80)
    print(f"Historical Archive Status : {summary.archive_status}")
    print(f"Predictive Diagnostics    : {summary.diagnostics_status}")
    print(f"Candidate Experiments     : {summary.experiment_status}")
    print(f"Governance Registry       : {summary.governance_status}")
    print(f"Forward Shadow Ledger     : {summary.shadow_status}")
    print("-" * 80)

    if summary.critical_blockers:
        print("CRITICAL BLOCKERS:")
        for b in summary.critical_blockers:
            print(f"  [X] {b}")

    if summary.operational_warnings:
        print("OPERATIONAL WARNINGS:")
        for w in summary.operational_warnings:
            print(f"  [!] {w}")

    if summary.governance_recommendations:
        print("GOVERNANCE DIRECTIVES:")
        for g in summary.governance_recommendations:
            print(f"  [>] {g}")

    if args.output_dir:
        print("-" * 80)
        print(f"Artifacts successfully written to: {args.output_dir}")
        print("  - pipeline_summary.json")
        print("  - RESEARCH_AUDIT_REPORT.md")
    print("=" * 80)

    return 0 if summary.overall_status in ("HEALTHY", "CAUTION") else 1


def status_command(args: argparse.Namespace) -> int:
    config = PipelineConfig(
        archive_root=args.archive,
        shadow_ledger_dir=args.shadow_ledger,
        governance_dir=args.governance,
        symbols=args.symbols.split(",") if args.symbols else None,
        exchange=args.exchange,
        auto_propose_experiments=False,
    )
    pipeline = ResearchPipeline(config)
    summary = pipeline.execute()

    print(f"Research Subsystems Health: {summary.overall_status}")
    print(f"  Archive       : {summary.archive_status}")
    print(f"  Shadow Ledger : {summary.shadow_status}")
    print(f"  Governance    : {summary.governance_status}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.evaluation.pipeline_cli",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # Subcommand: run
    run_p = subparsers.add_parser("run", help="Execute complete continuous learning pipeline")
    run_p.add_argument("--archive", required=True, type=Path, help="Path to historical market archive root")
    run_p.add_argument("--run-directory", type=Path, default=None, help="Path to completed replay run directory")
    run_p.add_argument("--shadow-ledger", type=Path, default=None, help="Path to shadow prediction ledger directory")
    run_p.add_argument("--governance", type=Path, default=None, help="Path to governance registry directory")
    run_p.add_argument("--split-file", type=Path, default=None, help="Path to custom purged TimeSplit JSON file")
    run_p.add_argument("--output-dir", type=Path, default=None, help="Output destination folder for artifacts")
    run_p.add_argument("--symbols", type=str, default=None, help="Comma-separated symbols to check")
    run_p.add_argument("--exchange", type=str, default="NSE", help="Exchange identifier (default: NSE)")
    run_p.add_argument("--as-of", type=str, default=None, help="Evaluation cutoff ISO timestamp")
    run_p.add_argument("--horizon", type=str, default="short_term", choices=["short_term", "medium_term", "long_term"])
    run_p.add_argument("--target", type=str, default="UPSIDE", choices=["UPSIDE", "DOWNSIDE", "NEUTRAL"])
    run_p.add_argument("--no-experiments", action="store_true", default=False, help="Skip automated candidate experiment evaluation")
    run_p.add_argument("--drift-threshold", type=float, default=0.15, help="Maximum acceptable calibration drift (default: 0.15)")
    run_p.add_argument("--brier-threshold", type=float, default=0.25, help="Maximum acceptable forward Brier score (default: 0.25)")
    run_p.add_argument("--generated-at", type=str, default=None, help="Explicit ISO timestamp for reproducible runs")
    run_p.set_defaults(func=run_command)

    # Subcommand: status
    status_p = subparsers.add_parser("status", help="Display quick status of research subsystems")
    status_p.add_argument("--archive", required=True, type=Path, help="Path to historical market archive root")
    status_p.add_argument("--shadow-ledger", type=Path, default=None, help="Path to shadow prediction ledger directory")
    status_p.add_argument("--governance", type=Path, default=None, help="Path to governance registry directory")
    status_p.add_argument("--symbols", type=str, default=None, help="Comma-separated symbols to inspect")
    status_p.add_argument("--exchange", type=str, default="NSE", help="Exchange identifier")
    status_p.set_defaults(func=status_command)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
