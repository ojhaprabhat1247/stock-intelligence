"""Operator status for the daily verified capture: python -m app.historical_data.capture_status --symbols-file F

Read-only: never creates, repairs, locks or backfills anything. Only VERIFIED_POINT_IN_TIME bars whose
provenance carries the forward-capture verification basis count as captured; current-only downloads
never do. A session whose capture window (close + 60 min .. next open) has closed without a verified
bar is MISSED permanently: it is reported, never fabricated.

Status: HEALTHY, PARTIAL, STALE, BLOCKED, CORRUPT or NO_HISTORY (exit 0, 1, 1, 2, 3, 1).
"""
import argparse
from datetime import date
import json
from pathlib import Path
import sys

from app.backtesting.models import utc
from app.data.calendar_service import get_next_trading_day, get_previous_trading_day
from app.data.market_clock import get_expected_trading_date
from app.technical_v2.bars import session_bounds
from .capture_lock import owner_state
from .daily_bar_capture import (IST, MIN_VERIFIED_SETTLEMENT_DELAY, VERIFICATION_BASIS, CaptureReason,
                                SystemicFailure, _calendar_identity, load_receipt, utc_now)
from .models import RecordType, VerificationStatus
from .store import ArchiveCorruptionError, ArchiveStore

STATUS_SCHEMA_VERSION = "capture-status-v1.0"
EXIT_CODES = {"HEALTHY": 0, "PARTIAL": 1, "STALE": 1, "NO_HISTORY": 1, "BLOCKED": 2, "CORRUPT": 3}
TIMING_REASONS = {CaptureReason.SESSION_NOT_COMPLETED, CaptureReason.NOT_LATEST_SESSION,
                  CaptureReason.CAPTURE_WINDOW_EXPIRED, CaptureReason.NON_TRADING_DAY}


def is_forward_capture(record):
    return (record.verification_status == VerificationStatus.VERIFIED_POINT_IN_TIME
            and record.provenance.get("verification_basis") == VERIFICATION_BASIS)


def load_receipts(root):
    receipts, corrupt = [], []
    for path in sorted((Path(root) / "capture_runs").glob("*.json")):
        try:
            receipts.append((load_receipt(path), path))
        except (ArchiveCorruptionError, ValueError, KeyError, TypeError):
            corrupt.append(path.name)
    receipts.sort(key=lambda item: (item[0].finished_at, item[0].run_id))
    return receipts, corrupt


def calendar_readiness(exchange, now):
    """Latest completed session if the verified calendar can resolve it and the next session; else a reason."""
    local = utc(now).astimezone(IST)
    try:
        for value in _calendar_identity(exchange, [local.year]).values():
            if utc(value["verified_at"]) > utc(now):
                return None, CaptureReason.CALENDAR_UNVERIFIED
        latest = get_expected_trading_date(exchange, local)
        session_bounds(latest, exchange)
        session_bounds(get_next_trading_day(latest, exchange), exchange)
    except SystemicFailure as error:
        return None, error.reason
    except (TypeError, ValueError) as error:
        message = str(error).upper()
        return None, (CaptureReason.SPECIAL_SESSION_UNSCHEDULED if "SPECIAL" in message
                      else CaptureReason.CALENDAR_UNAVAILABLE)
    return latest, None


def session_window(session, exchange, now):
    """(window, close) where window is NOT_YET, OPEN, CLOSED or TIMING_UNRESOLVED."""
    try:
        _, close = session_bounds(session, exchange)
        next_open, _ = session_bounds(get_next_trading_day(session, exchange), exchange)
    except ValueError:
        return "TIMING_UNRESOLVED", None
    now = utc(now)
    if now < utc(close.to_pydatetime() + MIN_VERIFIED_SETTLEMENT_DELAY):
        return "NOT_YET", close
    return ("OPEN" if now < utc(next_open.to_pydatetime()) else "CLOSED"), close


def recent_sessions(exchange, latest, since, limit):
    sessions, day = [], latest
    while day >= since and len(sessions) < limit:
        sessions.append(day)
        try:
            day = get_previous_trading_day(day, exchange)
        except ValueError:
            break
    return sessions


def capture_status(root, symbols=(), *, exchange="NSE", now=None, lookback=10):
    now = utc(now or utc_now())
    root = Path(root)
    store = ArchiveStore(root)
    report = {"schema_version": STATUS_SCHEMA_VERSION, "checked_at": now.isoformat(), "exchange": exchange,
              "archive_root": str(root), "lock": owner_state(root)}
    receipts, corrupt_receipts = load_receipts(root)
    report["receipts"] = {"count": len(receipts) + len(corrupt_receipts), "corrupt": corrupt_receipts}
    try:
        counts = store.verify()
        bars = store.read(RecordType.BAR)
    except ArchiveCorruptionError as error:
        report.update(status="CORRUPT", archive={"integrity": "CORRUPT", "error": str(error)})
        return report
    captured = [b for b in bars if is_forward_capture(b)]
    report["archive"] = {"integrity": "CORRUPT" if corrupt_receipts else "OK", "record_counts": counts,
        "bar_records": len(bars), "verified_forward_capture_bars": len(captured),
        "current_only_bars": sum(b.verification_status == VerificationStatus.CURRENT_ONLY_UNVERIFIED for b in bars)}
    configured = sorted({str(s).strip().upper() for s in symbols if str(s).strip()})
    source = "CONFIG" if configured else "NONE"
    if not configured and receipts:
        configured, source = sorted(receipts[-1][0].requested_symbols), "LAST_RECEIPT"
    report.update(configured_symbols=configured, symbol_source=source)
    last = receipts[-1] if receipts else None
    report["last_receipt"] = None if last is None else {
        "run_id": last[0].run_id, "session_date": last[0].session_date, "status": last[0].status,
        "started_at": last[0].started_at, "finished_at": last[0].finished_at,
        "primary_provider": last[0].primary_provider, "verifying_providers": list(last[0].verifying_providers),
        "systemic_reasons": list(last[0].systemic_reasons), "counts": last[0].counts, "path": str(last[1])}
    attempted = sorted({r.session_date for r, _ in receipts if r.session_date})
    by_session = {}
    for bar in captured:
        by_session.setdefault(bar.event_date(), set()).add(bar.symbol)
    full = [s for s, have in by_session.items() if configured and set(configured) <= have]
    report.update(last_attempted_session=attempted[-1] if attempted else None,
                  last_session_with_verified_bar=max(by_session, default=None),
                  last_fully_captured_session=max(full, default=None))
    latest, calendar_reason = calendar_readiness(exchange, now)
    report["calendar"] = {"ready": latest is not None, "reason": calendar_reason}
    report["latest_completed_session"] = latest.isoformat() if latest else None
    if corrupt_receipts:
        report["status"] = "CORRUPT"
        return report
    if latest is None:
        report["status"] = "BLOCKED"
        return report
    if not receipts and not captured:
        report.update(status="NO_HISTORY", sessions=[], gaps={"missed_sessions": [], "partial_sessions": []},
                      consecutive_missed_or_partial=0, tracking_since=None)
        return report
    tracked = [s for s in attempted] + list(by_session)
    since = min(tracked)
    report["tracking_since"] = since
    sessions = []
    for day in recent_sessions(exchange, latest, date.fromisoformat(since), lookback):
        key = day.isoformat()
        window, close = session_window(day, exchange, now)
        have = sorted(by_session.get(key, set()) & set(configured)) if configured else sorted(by_session.get(key, ()))
        missing = sorted(set(configured) - set(have))
        if window == "TIMING_UNRESOLVED":
            state = "TIMING_UNRESOLVED"
        elif have and not missing:
            state = "COMPLETE"
        elif window == "CLOSED":
            state = "PARTIAL" if have else "MISSED"
        else:
            state = "PENDING"
        sessions.append({"session": key, "state": state, "window": window,
                         "close": close.isoformat() if close is not None else None, "captured_symbols": have,
                         "missing_symbols": missing,
                         "attempts": [r.run_id for r, _ in receipts if r.session_date == key]})
    report["sessions"] = sessions
    report["latest_session"] = sessions[0] if sessions else None
    report["gaps"] = {"missed_sessions": [s["session"] for s in sessions if s["state"] == "MISSED"],
                      "partial_sessions": [{"session": s["session"], "missing_symbols": s["missing_symbols"]}
                                           for s in sessions if s["state"] == "PARTIAL"]}
    settled = [s for s in sessions if s["state"] in {"COMPLETE", "PARTIAL", "MISSED"}]
    streak = 0
    for item in settled:
        if item["state"] == "COMPLETE":
            break
        streak += 1
    report["consecutive_missed_or_partial"] = streak
    current = sessions[0] if sessions else None
    blocked = (last is not None and last[0].status == "BLOCKED" and current is not None
               and current["state"] == "PENDING" and last[0].session_date in (None, current["session"])
               and not set(last[0].systemic_reasons) <= TIMING_REASONS)
    if blocked:
        report["status"] = "BLOCKED"
    elif settled:
        report["status"] = {"COMPLETE": "HEALTHY", "PARTIAL": "PARTIAL", "MISSED": "STALE"}[settled[0]["state"]]
    else:
        report["status"] = "PARTIAL"
    return report


def human(report):
    lines = [f"status: {report['status']}", f"latest completed session: {report.get('latest_completed_session')}",
             f"calendar ready: {report.get('calendar', {}).get('ready')}",
             f"verified forward-captured bars: {report.get('archive', {}).get('verified_forward_capture_bars')}",
             f"receipts: {report['receipts']['count']}"]
    latest = report.get("latest_session")
    if latest:
        lines.append(f"latest session {latest['session']}: {latest['state']} (missing: {', '.join(latest['missing_symbols']) or 'none'})")
    gaps = report.get("gaps") or {}
    if gaps.get("missed_sessions"):
        lines.append("missed sessions (cannot be recovered as verified): " + ", ".join(gaps["missed_sessions"]))
    for item in gaps.get("partial_sessions", []):
        lines.append(f"partial session {item['session']}: missing {', '.join(item['missing_symbols'])}")
    lines.append(f"lock: {report['lock']['state']}")
    return "\n".join(lines)


def main(argv=None):
    from .capture_runner import DEFAULT_ROOT, ConfigError, load_symbols_file
    parser = argparse.ArgumentParser(description="Report verified daily capture health (read-only).")
    parser.add_argument("--archive-root", default=DEFAULT_ROOT)
    parser.add_argument("--symbols", default="")
    parser.add_argument("--symbols-file")
    parser.add_argument("--benchmarks", default="")
    parser.add_argument("--exchange", default="NSE")
    parser.add_argument("--lookback", type=int, default=10)
    parser.add_argument("--format", choices=("json", "text"), default="json")
    args = parser.parse_args(argv)
    symbols = [s for s in args.symbols.split(",") if s.strip()] + [s for s in args.benchmarks.split(",") if s.strip()]
    if args.symbols_file:
        try:
            symbols += load_symbols_file(args.symbols_file)
        except ConfigError as error:
            print(str(error), file=sys.stderr)
            return 2
    report = capture_status(args.archive_root, symbols, exchange=args.exchange.strip().upper(),
                            lookback=max(1, args.lookback))
    print(human(report) if args.format == "text" else json.dumps(report, indent=2, sort_keys=True, default=str))
    return EXIT_CODES[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
