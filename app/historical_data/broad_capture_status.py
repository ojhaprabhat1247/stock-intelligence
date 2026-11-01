"""Read-only health of broad-universe verified capture: python -m app.historical_data.broad_capture_status

Never creates, repairs, locks, fetches or backfills anything. Coverage comes from archived
VERIFIED_POINT_IN_TIME forward-capture bars for each session's active frozen plan; checkpoints only
explain why symbols are still missing. A session whose capture window (close + settlement .. next
open) closed with symbols missing keeps them MISSED permanently: they are never recaptured as verified.
A session is COMPLETE only when every plan symbol and every plan benchmark is archived; a LIMITED test
plan is never reported as broad-universe coverage.

Status: HEALTHY, PARTIAL, STALE, BLOCKED, CORRUPT or NO_HISTORY (exit 0, 1, 1, 2, 3, 1).
"""
import argparse
from datetime import date
import json
import sys

from app.backtesting.models import utc
from .broad_capture_plan import FULL_PLAN, PlanCorruptionError, SessionPlanStore, coverage, list_sessions, write_missing
from .capture_lock import owner_state
from .capture_status import TIMING_REASONS, calendar_readiness, recent_sessions, session_window
from .daily_bar_capture import utc_now
from .store import ArchiveCorruptionError, ArchiveStore

STATUS_SCHEMA_VERSION = "broad-capture-status-v1.0"
EXIT_CODES = {"HEALTHY": 0, "PARTIAL": 1, "STALE": 1, "NO_HISTORY": 1, "BLOCKED": 2, "CORRUPT": 3}


def _session_detail(store, plans, sample):
    plan, activations = plans.active()
    if plan is None:
        return None
    checkpoint = plans.load_checkpoint(plan.plan_hash)
    report, missing, _ = coverage(store, plan, checkpoint)
    invocations = (checkpoint or {}).get("invocations", [])
    last = invocations[-1] if invocations else None
    return {"plan": {"plan_hash": plan.plan_hash, "plan_kind": plan.plan_kind, "limit": plan.limit,
                     "revision": len(activations), "universe_hash": plan.universe_hash,
                     "universe_labels": list(plan.universe_labels), "provider": plan.provider,
                     "batch_size": plan.batch_size, "benchmarks": list(plan.benchmarks), "created_at": plan.created_at},
            "coverage": report, "missing": missing, "missing_sample": missing[:sample],
            "last_invocation": last, "invocation_count": len(invocations)}


def broad_capture_status(root, *, exchange="NSE", now=None, lookback=10, missing_sample=20, session_date=None):
    now = utc(now or utc_now())
    store = ArchiveStore(root)
    report = {"schema_version": STATUS_SCHEMA_VERSION, "checked_at": now.isoformat(), "exchange": exchange,
              "archive_root": str(root), "lock": owner_state(root),
              "universe_kind": "CURRENT_OPERATIONAL_CAPTURE_UNIVERSE (NOT_SURVIVORSHIP_FREE_EVIDENCE)"}
    try:
        store.verify()
        planned = {}
        for key in list_sessions(root, exchange):
            detail = _session_detail(store, SessionPlanStore(root, exchange, key), missing_sample)
            if detail is not None:
                planned[key] = detail
    except PlanCorruptionError as error:
        report.update(status="CORRUPT", plan_state={"integrity": "CORRUPT", "error": str(error)})
        return report
    except ArchiveCorruptionError as error:
        report.update(status="CORRUPT", archive={"integrity": "CORRUPT", "error": str(error)})
        return report
    report["archive"] = {"integrity": "OK"}
    latest, calendar_reason = calendar_readiness(exchange, now)
    report["calendar"] = {"ready": latest is not None, "reason": calendar_reason}
    report["latest_completed_session"] = latest.isoformat() if latest else None
    if latest is None:
        report["status"] = "BLOCKED"
        return report
    if not planned:
        report.update(status="NO_HISTORY", sessions=[], missed_sessions=[])
        return report
    min_date = date.fromisoformat(session_date) if session_date else date.fromisoformat(min(planned))
    effective_lookback = max(lookback, (latest - min_date).days + 5) if session_date else lookback
    sessions = []
    for day in recent_sessions(exchange, latest, min_date, effective_lookback):
        key = day.isoformat()
        window, _ = session_window(day, exchange, now)
        detail = planned.get(key)
        if window == "TIMING_UNRESOLVED":
            state = "TIMING_UNRESOLVED"
        elif detail is not None and detail["coverage"]["complete"]:
            state = "COMPLETE" if detail["plan"]["plan_kind"] == FULL_PLAN else "LIMITED_COMPLETE"
        elif window == "CLOSED":
            state = "PARTIAL" if detail is not None and detail["coverage"]["verified_archived"] else "MISSED"
        else:
            state = "IN_PROGRESS" if detail is not None else "PENDING"
        item = {"session": key, "state": state, "window": window}
        if detail is not None:
            cov = detail["coverage"]
            item.update(plan=detail["plan"], expected_universe_count=cov["requested_symbols"],
                        universe_size=cov["universe_size"], captured_count=cov["verified_archived"],
                        coverage_percent=cov["coverage_percent"], missing_count=cov["missing_count"],
                        missing_sample=detail["missing_sample"], completed_batches=cov["completed_batches"],
                        total_batches=cov["total_batches"], benchmarks=cov["benchmarks"],
                        missing_reasons=cov["missing_reasons"],
                        checkpoint_inconsistencies=cov["checkpoint_inconsistencies"],
                        systemic_failures=(detail["last_invocation"] or {}).get("systemic_reasons", []),
                        last_invocation=detail["last_invocation"])
        sessions.append(item)
    report["sessions"] = sessions
    report["missed_sessions"] = [s["session"] for s in sessions if s["state"] == "MISSED"]
    selected = next((s for s in sessions if s["session"] == session_date), None) if session_date else (
        next((s for s in sessions if "plan" in s), None))
    report["latest_session"] = selected
    report["missing_symbols_all"] = planned[selected["session"]]["missing"] if selected and "plan" in selected else []
    current = sessions[0]
    reasons = []
    last = current.get("last_invocation") or {}
    systemic = set(last.get("systemic_reasons") or [])
    if current["state"] in {"PENDING", "IN_PROGRESS"} and systemic and not systemic <= TIMING_REASONS:
        status = "BLOCKED"
        reasons.append("LAST_RUN_STOPPED_ON_SYSTEMIC_FAILURE")
    elif current["state"] == "IN_PROGRESS":
        status = "PARTIAL"
        reasons.append("LATEST_SESSION_INCOMPLETE_WINDOW_OPEN")
    else:
        settled = [s for s in sessions if s["state"] in {"COMPLETE", "LIMITED_COMPLETE", "PARTIAL", "MISSED"}]
        state = settled[0]["state"] if settled else None
        status = {"COMPLETE": "HEALTHY", "LIMITED_COMPLETE": "PARTIAL", "PARTIAL": "PARTIAL",
                  "MISSED": "STALE", None: "PARTIAL"}[state]
        if state == "LIMITED_COMPLETE":
            reasons.append("LIMITED_TEST_PLAN_IS_NOT_BROAD_UNIVERSE_COVERAGE")
        elif state == "PARTIAL":
            reasons.append("SESSION_WINDOW_CLOSED_WITH_MISSING_SYMBOLS")
        elif state == "MISSED":
            reasons.append("SESSION_MISSED")
        elif state is None:
            reasons.append("NO_SETTLED_SESSION_YET")
    if any(s.get("benchmarks") and any(v != "CAPTURED" for v in s["benchmarks"].values())
           for s in sessions[:1]):
        reasons.append("REQUIRED_BENCHMARK_MISSING")
    report.update(status=status, partial_reasons=reasons)
    return report


def human(report):
    lines = [f"status: {report['status']}", f"latest completed session: {report.get('latest_completed_session')}",
             f"calendar ready: {report.get('calendar', {}).get('ready')}", f"lock: {report['lock']['state']}"]
    session = report.get("latest_session")
    if session and "plan" in session:
        lines += [f"session {session['session']}: {session['state']} ({session['plan']['plan_kind']}, "
                  f"plan {session['plan']['plan_hash'][:16]})",
                  f"captured {session['captured_count']}/{session['expected_universe_count']} "
                  f"({session['coverage_percent']}%), missing {session['missing_count']}, "
                  f"batches {session['completed_batches']}/{session['total_batches']}",
                  "benchmarks: " + ", ".join(f"{k}={v}" for k, v in session["benchmarks"].items()),
                  "missing sample: " + (", ".join(session["missing_sample"]) or "none")]
        if session["systemic_failures"]:
            lines.append("systemic failures: " + ", ".join(session["systemic_failures"]))
    if report.get("missed_sessions"):
        lines.append("missed sessions (cannot be recovered as verified): " + ", ".join(report["missed_sessions"]))
    if report.get("partial_reasons"):
        lines.append("reasons: " + ", ".join(report["partial_reasons"]))
    return "\n".join(lines)


def main(argv=None):
    from .capture_runner import DEFAULT_ROOT
    parser = argparse.ArgumentParser(description="Report broad-universe verified capture health (read-only).")
    parser.add_argument("--archive-root", default=DEFAULT_ROOT)
    parser.add_argument("--exchange", default="NSE")
    parser.add_argument("--lookback", type=int, default=10)
    parser.add_argument("--session-date")
    parser.add_argument("--now", help="Simulated current time ISO format for deterministic evaluation")
    parser.add_argument("--missing-sample", type=int, default=20)
    parser.add_argument("--output-missing", help="Write the selected session's missing symbols to FILE")
    parser.add_argument("--format", choices=("json", "text"), default="json")
    args = parser.parse_args(argv)
    report = broad_capture_status(args.archive_root, exchange=args.exchange.strip().upper(),
                                  lookback=max(1, args.lookback), missing_sample=min(max(0, args.missing_sample), 1000),
                                  session_date=args.session_date, now=args.now)
    missing = report.pop("missing_symbols_all", [])
    if args.output_missing and report.get("latest_session"):
        report["missing_file"] = write_missing(args.output_missing, missing)
    print(human(report) if args.format == "text" else json.dumps(report, indent=2, sort_keys=True, default=str))
    return EXIT_CODES[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
