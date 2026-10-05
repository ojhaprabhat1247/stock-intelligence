"""Read-only corporate-action coverage and reconciliation report.

    python -m app.historical_data.corporate_action_status [--symbols RELIANCE,TCS] \
        [--from 2024-01-01 --to 2024-12-31] [--at 2025-01-01T00:00:00+05:30] [--format text]

Per symbol: action counts, verified announcements versus verified
reconciliations, unreconciled SPLIT/BONUS, conflicts, ex-date span, actions in
the requested range and whether an adjustment factor can be computed safely.
Statuses: HEALTHY, PARTIAL, UNRECONCILED, CONFLICT, NO_HISTORY, CORRUPT.
"""
import argparse
from datetime import date, datetime, timezone
import json
from pathlib import Path
import sys

from app.backtesting.archives import ArchiveError
from app.backtesting.models import utc
from .corporate_action_evidence import EvidenceState
from .corporate_action_ingest import DEFAULT_ROOT, load_receipts
from .corporate_actions import SHARE_COUNT_ACTIONS, CorporateActionLedger, details, is_reconciliation_revision, lifecycle
from .models import RecordType, VerificationStatus
from .store import ArchiveCorruptionError, ArchiveStore

STATUS_SCHEMA_VERSION = "corporate-action-status-v1.0"
EXIT_CODES = {"HEALTHY": 0, "PARTIAL": 1, "UNRECONCILED": 1, "NO_HISTORY": 1, "CONFLICT": 2, "CORRUPT": 3}
SEVERITY = ["HEALTHY", "NO_HISTORY", "PARTIAL", "UNRECONCILED", "CONFLICT", "CORRUPT"]
CONFLICT_OUTCOMES = {"CONFLICT"}
VERIFIED_STATES = {EvidenceState.VERIFIED_ANNOUNCEMENT.value, EvidenceState.VERIFIED_TERMS.value,
                   EvidenceState.VERIFIED_RECONCILIATION.value, EvidenceState.CANCELLED.value, "VERIFIED"}


def symbol_report(store, symbol, at, receipts, quarantined, start=None, end=None):
    ledger = CorporateActionLedger(store)
    records = ledger.events(symbol)
    groups = ledger.groups(symbol)
    resolved = {a.action_key: a for a in ledger.resolved_as_of(symbol, at)}
    counts = {s.value: sum(1 for r in records if r.verification_status == s) for s in VerificationStatus}
    verified_announcements = sum(1 for a in resolved.values() if a.state in VERIFIED_STATES)
    reconciled = sum(1 for a in resolved.values() if a.record.reconciliation_status == "VERIFIED_RECONCILIATION"
                     and lifecycle(a.record) == "ACTIVE")
    share_rows, unreconciled = [], 0
    for key, group in sorted(groups.items()):
        if not any(r.action_type in SHARE_COUNT_ACTIONS for r in group):
            continue
        action = resolved.get(key)
        base = [r for r in group if not is_reconciliation_revision(r)]
        latest = max(base or group, key=lambda r: (r.available_at is not None, r.available_at or at, r.action_id))
        state = action.state if action else details(latest).get("evidence_state") or latest.verification_status.value
        is_cancelled = action is not None and not action.conflict and lifecycle(action.record) != "ACTIVE"
        ok = (action is not None and not action.conflict
              and action.record.reconciliation_status == "VERIFIED_RECONCILIATION")
        if not ok and not is_cancelled:
            unreconciled += 1
        record = action.record if action else latest
        share_rows.append({"action_key": key, "action_type": record.action_type, "ex_date": record.ex_date,
                           "ratio_from": record.ratio_from, "ratio_to": record.ratio_to, "state_at_T": state,
                           "known_at_T": action is not None, "reconciled": ok, "cancelled": is_cancelled,
                           "revisions": len(group), "superseded_at_T": len(action.superseded) if action else 0})
    conflicts, rejections = 0, {}
    for receipt in receipts:
        for result in receipt.get("results", []):
            if result.get("symbol") != symbol:
                continue
            if result.get("outcome") in CONFLICT_OUTCOMES:
                conflicts += 1
            elif result.get("outcome") in ("REJECTED", "NOT_RECONCILED") and result.get("reason"):
                rejections[result["reason"]] = rejections.get(result["reason"], 0) + 1
    quarantine = {}
    for row in quarantined:
        if (row.get("payload") or {}).get("symbol") == symbol:
            quarantine[row["reason"]] = quarantine.get(row["reason"], 0) + 1
    in_range, factor = [], None
    if start and end:
        in_range = [{"action_key": k, "action_type": a.record.action_type, "ex_date": a.record.ex_date,
                     "state_at_T": a.state, "lifecycle": lifecycle(a.record)}
                    for k, a in sorted(resolved.items()) if start < a.record.ex_date <= end]
        try:
            factor = {"safe": True, "factor": ledger.adjustment_factor(symbol, at, after=start, through=end)}
        except ArchiveError as error:
            factor = {"safe": False, "reason": str(error)}
    ex_dates = sorted(r.ex_date for r in records)
    lifecycle_conflicts = sorted(k for k, a in resolved.items() if a.conflict)
    if not records:
        status = "NO_HISTORY"
    elif conflicts or lifecycle_conflicts:
        status = "CONFLICT"
    elif unreconciled:
        status = "UNRECONCILED"
    elif (len(resolved) < len(groups) or any(a.state == EvidenceState.VERIFIED_ANNOUNCEMENT.value for a in resolved.values())
          or (factor is not None and not factor["safe"])):
        status = "PARTIAL"
    else:
        status = "HEALTHY"
    return {"symbol": symbol, "status": status, "total_actions": len(groups), "total_records": len(records),
            "record_counts": counts, "known_at_T": len(resolved), "verified_announcements": verified_announcements,
            "verified_reconciled": reconciled, "unreconciled_share_count_actions": unreconciled,
            "conflicts": conflicts, "effective_history_conflicts": lifecycle_conflicts,
            "earliest_ex_date": ex_dates[0] if ex_dates else None,
            "latest_ex_date": ex_dates[-1] if ex_dates else None, "share_count_actions": share_rows,
            "range": {"after": start, "through": end, "actions": in_range} if start and end else None,
            "adjustment_factor": factor, "ingest_rejections": dict(sorted(rejections.items())),
            "quarantined": dict(sorted(quarantine.items()))}


def corporate_action_status(root, symbols=(), *, at=None, start=None, end=None):
    at = utc(at) if at is not None else datetime.now(timezone.utc)
    for value in (start, end):
        if value is not None:
            date.fromisoformat(value)
    root = Path(root)
    report = {"schema": STATUS_SCHEMA_VERSION, "generated_at": datetime.now(timezone.utc).isoformat(),
              "as_of": at.isoformat(), "archive_root": str(root), "symbols": []}
    requested = sorted({s.strip().upper() for s in symbols if s.strip()})
    if not root.exists():
        report.update(status="NO_HISTORY", integrity="NO_ARCHIVE",
                      symbols=[{"symbol": s, "status": "NO_HISTORY"} for s in requested])
        return report
    store = ArchiveStore(root)
    try:
        store.verify()
        receipts = load_receipts(root)
        quarantined = store.quarantined(RecordType.CORPORATE_ACTION)
        names = requested or store.keys(RecordType.CORPORATE_ACTION)
        report["symbols"] = [symbol_report(store, s, at, receipts, quarantined, start, end) for s in names]
    except (ArchiveCorruptionError, ValueError, KeyError) as error:
        report.update(status="CORRUPT", integrity="CORRUPT", detail=type(error).__name__)
        return report
    report["integrity"] = "OK"
    statuses = [s["status"] for s in report["symbols"]] or ["NO_HISTORY"]
    report["status"] = max(statuses, key=SEVERITY.index)
    return report


def human(report):
    lines = [f"status: {report['status']} (integrity {report.get('integrity')}, as of {report['as_of']})"]
    for s in report["symbols"]:
        line = (f"{s['symbol']}: {s['status']} actions {s.get('total_actions', 0)}, verified announcements "
                f"{s.get('verified_announcements', 0)}, reconciled {s.get('verified_reconciled', 0)}, "
                f"unreconciled split/bonus {s.get('unreconciled_share_count_actions', 0)}, conflicts {s.get('conflicts', 0)}")
        factor = s.get("adjustment_factor")
        if factor:
            line += f", factor {'%.6f' % factor['factor'] if factor['safe'] else 'UNSAFE ' + factor['reason']}"
        lines.append(line)
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Report corporate-action coverage and reconciliation (read-only).")
    parser.add_argument("--archive-root", default=DEFAULT_ROOT)
    parser.add_argument("--symbols", default="", help="Comma-separated symbols (default: all archived)")
    parser.add_argument("--at", help="Replay time T (ISO-8601 with offset); default now")
    parser.add_argument("--from", dest="start", help="Range start (exclusive), YYYY-MM-DD")
    parser.add_argument("--to", dest="end", help="Range end (inclusive), YYYY-MM-DD")
    parser.add_argument("--format", choices=("json", "text"), default="json")
    args = parser.parse_args(argv)
    if bool(args.start) != bool(args.end):
        parser.error("--from and --to must be given together")
    try:
        at = utc(datetime.fromisoformat(args.at)) if args.at else None
        if at is not None and datetime.fromisoformat(args.at).tzinfo is None:
            raise ValueError
        report = corporate_action_status(args.archive_root, args.symbols.split(","), at=at, start=args.start, end=args.end)
    except ValueError:
        parser.error("invalid --at/--from/--to")
    print(human(report) if args.format == "text" else json.dumps(report, indent=2, sort_keys=True))
    return EXIT_CODES.get(report["status"], 1)


if __name__ == "__main__":
    sys.exit(main())
