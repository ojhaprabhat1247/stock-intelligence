"""Archive Session Sequence Verifier & Maturity Planner.

Audits the historical bar archive against the official verified exchange calendar
(NSE trading days) to determine:
1. Session continuity: identifies missing dates and capture gaps between start and end.
2. Technical lookback readiness: verifies whether >= 6 consecutive bars exist (required by technical_v2).
3. Forward label maturity: determines if >= 20 sessions (short_term), >= 63 (medium_term),
   or >= 252 (long_term) exist to mature forward labels.
4. Corporate action & price comparability status: checks whether share-count actions
   occurred in the span and whether verified reconciliation exists.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sys
from typing import Any

from app.backtesting.models import canonical, utc
from app.data.calendar_service import is_trading_day
from .corporate_actions import CorporateActionLedger, SHARE_COUNT_ACTIONS
from .market_archive import MarketArchive
from .store import ArchiveStore


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SymbolSequenceReport:
    symbol: str
    exchange: str
    start_date: str | None
    end_date: str | None
    captured_sessions_count: int
    expected_trading_days_count: int
    missing_sessions: list[str]
    missing_sessions_count: int
    session_continuity: str
    technical_lookback_ready: bool
    short_term_mature: bool
    medium_term_mature: bool
    long_term_mature: bool
    corporate_actions_recorded: int
    price_comparability_status: str
    readiness_diagnosis: str
    recommendation: str


@dataclass(frozen=True)
class ArchiveSequenceAudit:
    schema: str
    evaluated_at: str
    archive_root: str
    exchange: str
    symbols_evaluated_count: int
    ready_for_replay_count: int
    gaps_detected_count: int
    symbols: dict[str, Any]


# ---------------------------------------------------------------------------
# Audit Logic
# ---------------------------------------------------------------------------
def audit_symbol_sequence(
    store: ArchiveStore,
    symbol: str,
    *,
    exchange: str = "NSE",
    as_of: datetime | None = None,
) -> SymbolSequenceReport:
    """Audit bar sequence continuity and maturity for a single symbol."""
    market = MarketArchive(store)
    ledger = CorporateActionLedger(store)

    versions = market.versions(symbol)
    if as_of:
        versions = [v for v in versions if v.available_at and utc(v.available_at) <= as_of]

    if not versions:
        return SymbolSequenceReport(
            symbol=symbol,
            exchange=exchange,
            start_date=None,
            end_date=None,
            captured_sessions_count=0,
            expected_trading_days_count=0,
            missing_sessions=[],
            missing_sessions_count=0,
            session_continuity="NO_BARS_ARCHIVED",
            technical_lookback_ready=False,
            short_term_mature=False,
            medium_term_mature=False,
            long_term_mature=False,
            corporate_actions_recorded=0,
            price_comparability_status="UNAVAILABLE",
            readiness_diagnosis="NO_ARCHIVED_DATA",
            recommendation="Capture daily bars for this symbol before running replay.",
        )

    # Sort versions chronologically by event date
    sorted_versions = sorted(versions, key=lambda v: v.event_date())
    captured_dates = sorted({v.event_date() for v in sorted_versions})
    start_str = captured_dates[0]
    end_str = captured_dates[-1]

    d_start = date.fromisoformat(start_str)
    d_end = date.fromisoformat(end_str)

    # Walk exchange calendar from start to end
    expected_trading_days: list[str] = []
    curr = d_start
    while curr <= d_end:
        if is_trading_day(curr, exchange):
            expected_trading_days.append(curr.isoformat())
        curr += timedelta(days=1)

    captured_set = set(captured_dates)
    missing = [d for d in expected_trading_days if d not in captured_set]

    captured_count = len(captured_dates)
    expected_count = len(expected_trading_days)
    missing_count = len(missing)

    continuity = "CONTINUOUS_NO_GAPS" if missing_count == 0 else "GAPS_DETECTED"

    # Threshold checks
    lookback_ready = captured_count >= 6
    short_mature = captured_count >= 26     # 6 lookback + 20 forward sessions
    medium_mature = captured_count >= 69    # 6 lookback + 63 forward sessions
    long_mature = captured_count >= 258     # 6 lookback + 252 forward sessions

    # Corporate action & comparability check
    events = ledger.events(symbol)
    span_actions = [
        e for e in events
        if e.action_type in SHARE_COUNT_ACTIONS and start_str <= e.ex_date <= end_str
    ]

    all_comparable_attested = all(v.comparable_prices_verified for v in sorted_versions)
    if all_comparable_attested:
        comparability = "VERIFIED_COMPARABLE"
    elif not span_actions:
        comparability = "NO_ACTIONS_IN_SPAN_RAW_SERIES"
    else:
        # Check if all span actions have verified reconciliation
        resolved = ledger.resolved_as_of(symbol, as_of or datetime.now(timezone.utc))
        reconciled = [
            a for a in resolved
            if a.record.action_type in SHARE_COUNT_ACTIONS
            and a.record.reconciliation_status == "VERIFIED_RECONCILIATION"
            and start_str <= a.record.ex_date <= end_str
        ]
        comparability = (
            "VERIFIED_RECONCILED" if len(reconciled) == len(span_actions)
            else "UNRECONCILED_ACTION_DETECTED"
        )

    # Diagnosis & Recommendation
    if not lookback_ready:
        diagnosis = "INSUFFICIENT_LOOKBACK_BARS"
        recommendation = f"Capture at least {6 - captured_count} more session(s) to reach minimum 6-bar technical lookback."
    elif not short_mature:
        diagnosis = "INSUFFICIENT_FORWARD_SESSIONS"
        recommendation = f"Has {captured_count} session(s); requires at least 26 sessions to mature short_term predictions."
    elif continuity == "GAPS_DETECTED":
        diagnosis = "GAPS_REQUIRE_BACKFILL"
        recommendation = f"Missing {missing_count} intermediate session(s); backfill required for uninterrupted time-series."
    elif comparability == "UNRECONCILED_ACTION_DETECTED":
        diagnosis = "UNRECONCILED_CORPORATE_ACTION"
        recommendation = "Reconcile corporate actions in this span before comparing prices."
    else:
        diagnosis = "READY_FOR_REPLAY_AND_EVALUATION"
        recommendation = "Archive meets all depth, continuity, and maturity requirements for replay."

    return SymbolSequenceReport(
        symbol=symbol,
        exchange=exchange,
        start_date=start_str,
        end_date=end_str,
        captured_sessions_count=captured_count,
        expected_trading_days_count=expected_count,
        missing_sessions=missing,
        missing_sessions_count=missing_count,
        session_continuity=continuity,
        technical_lookback_ready=lookback_ready,
        short_term_mature=short_mature,
        medium_term_mature=medium_mature,
        long_term_mature=long_mature,
        corporate_actions_recorded=len(span_actions),
        price_comparability_status=comparability,
        readiness_diagnosis=diagnosis,
        recommendation=recommendation,
    )


def audit_archive_sequence(
    archive_root: Path | str,
    symbols: list[str] | None = None,
    *,
    exchange: str = "NSE",
    as_of: datetime | None = None,
) -> ArchiveSequenceAudit:
    """Audit the archive across multiple symbols."""
    store = ArchiveStore(Path(archive_root))
    bar_dir = store.root / "records" / "bar_version"

    if symbols:
        target_symbols = sorted({s.strip().upper() for s in symbols})
    elif bar_dir.exists():
        target_symbols = sorted({
            f.stem.replace("%5E", "^")
            for f in bar_dir.glob("*.jsonl")
        })
    else:
        target_symbols = []

    now_iso = as_of.isoformat() if as_of else datetime.now(timezone.utc).isoformat()
    symbol_reports: dict[str, Any] = {}
    ready_count = 0
    gaps_count = 0

    for sym in target_symbols:
        rep = audit_symbol_sequence(store, sym, exchange=exchange, as_of=as_of)
        symbol_reports[sym] = asdict(rep)
        if rep.readiness_diagnosis == "READY_FOR_REPLAY_AND_EVALUATION":
            ready_count += 1
        if rep.session_continuity == "GAPS_DETECTED":
            gaps_count += 1

    return ArchiveSequenceAudit(
        schema="stock-intelligence-sequence-audit-v1.0",
        evaluated_at=now_iso,
        archive_root=str(Path(archive_root).resolve()),
        exchange=exchange,
        symbols_evaluated_count=len(target_symbols),
        ready_for_replay_count=ready_count,
        gaps_detected_count=gaps_count,
        symbols=symbol_reports,
    )


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _format_text_table(audit: ArchiveSequenceAudit) -> str:
    lines = [
        "=" * 105,
        f"STOCK INTELLIGENCE ARCHIVE SEQUENCE AUDIT ({audit.exchange})",
        f"Evaluated At: {audit.evaluated_at} | Root: {audit.archive_root}",
        f"Symbols: {audit.symbols_evaluated_count} | Ready: {audit.ready_for_replay_count} | Gaps Detected: {audit.gaps_detected_count}",
        "=" * 105,
        f"{'Symbol':<10} {'Start':<12} {'End':<12} {'Bars':<6} {'Expected':<10} {'Gaps':<6} {'Lookback':<10} {'ShortTerm':<10} {'Diagnosis':<25}",
        "-" * 105,
    ]
    for sym, rep in sorted(audit.symbols.items()):
        start = rep.get("start_date") or "N/A"
        end = rep.get("end_date") or "N/A"
        bars = rep.get("captured_sessions_count", 0)
        exp = rep.get("expected_trading_days_count", 0)
        gaps = rep.get("missing_sessions_count", 0)
        lb = "READY" if rep.get("technical_lookback_ready") else "NO (<6)"
        st = "MATURE" if rep.get("short_term_mature") else "NO (<26)"
        diag = rep.get("readiness_diagnosis", "UNKNOWN")
        lines.append(
            f"{sym:<10} {start:<12} {end:<12} {bars:<6} {exp:<10} {gaps:<6} {lb:<10} {st:<10} {diag:<25}"
        )
    lines.append("=" * 105)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.historical_data.sequence_verifier",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--archive-root",
        type=Path,
        default=Path("storage/historical_archive"),
        help="Path to historical archive root (default: storage/historical_archive)",
    )
    parser.add_argument(
        "--symbols",
        help="Comma-separated symbols to audit (default: all archived symbols)",
    )
    parser.add_argument(
        "--exchange",
        default="NSE",
        help="Exchange code (default: NSE)",
    )
    parser.add_argument(
        "--as-of",
        help="Optional ISO-8601 evaluation cutoff timestamp",
    )
    parser.add_argument(
        "--format",
        choices=("json", "text"),
        default="text",
        help="Output format (default: text)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Write audit output to file",
    )
    args = parser.parse_args(argv)

    symbols_list = [s.strip().upper() for s in args.symbols.split(",")] if args.symbols else None
    as_of_dt = utc(args.as_of) if args.as_of else None

    audit = audit_archive_sequence(
        args.archive_root,
        symbols=symbols_list,
        exchange=args.exchange,
        as_of=as_of_dt,
    )

    if args.format == "json":
        output_str = canonical(asdict(audit)) + "\n"
    else:
        output_str = _format_text_table(audit) + "\n"

    if args.output:
        args.output.write_text(output_str, encoding="utf-8")
        print(f"sequence_verifier: wrote audit to {args.output}", file=sys.stderr)
    else:
        print(output_str, end="")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
