"""Broad-universe verified daily capture:
python -m app.historical_data.broad_capture_runner --provider ANGEL_ONE --batch-size 50 --benchmarks ^NSEI

Scales the unchanged DailyBarCapture -> HistoricalBarVersion -> MarketArchive -> ArchiveStore path
from a fixed symbol list to the current NSE cash-equity universe:
- one frozen, hash-identified plan per session (broad_capture_plan); the universe is computed once
  and never recalculated between batches or by a resume with the same settings;
- fixed-size batches, each a DailyBarCapture run, serial, with conservative operational pacing;
- resume = plan symbols that still lack an archived verified forward-capture bar (archive truth);
- bounded retries for transient provider failures only; systemic failures stop all further batches;
- the capture window (next session open) is re-checked before every batch and retry, and
  DailyBarCapture still refuses any bar whose clocks fall outside it;
- the archive-root ArchiveLock is held for the whole run (single writer).
Exit codes: 0 plan complete, 1 partial/retry-worthy, 2 blocked (config, systemic, lock held,
plan/universe unavailable), 3 archive or plan-state corruption, lock ambiguity.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
import math
import sys
import time

from .broad_capture_plan import (BROAD_CAPTURE_PROVIDERS, MAX_BATCH_SIZE, PlanCorruptionError, SessionPlanStore,
                                 UniverseUnavailable, build_plan, capture_universe, coverage, new_checkpoint,
                                 plan_request, archived_symbols, request_key, write_missing)
from .capture_lock import ALREADY_RUNNING, ArchiveLock, CaptureLockError
from .capture_runner import DEFAULT_ROOT, UnavailableProvider, append_ops_log, settlement_minutes
from .daily_bar_capture import (DEFAULT_BENCHMARKS, MIN_VERIFIED_SETTLEMENT_DELAY, CaptureReason, DailyBarCapture,
                                MarketDataProviderAdapter, Outcome, SystemicFailure, resolve_session, utc_now)
from .store import ArchiveCorruptionError, ArchiveStore
from app.backtesting.models import utc

EXIT_COMPLETED, EXIT_PARTIAL, EXIT_BLOCKED, EXIT_CORRUPT = 0, 1, 2, 3
# Conservative operational limits chosen by this project, NOT Angel One published API limits.
DEFAULT_BATCH_SIZE = 50
DEFAULT_SLEEP_BETWEEN_SYMBOLS = 0.35
DEFAULT_SLEEP_BETWEEN_BATCHES = 2.0
DEFAULT_MAX_ATTEMPTS = 3
MAX_ATTEMPTS_LIMIT = 5
DEFAULT_RETRY_BACKOFF = 2.0
MAX_PAUSE_SECONDS = 60.0
DEFAULT_MISSING_SAMPLE = 20
RETRYABLE_REASONS = frozenset({CaptureReason.PROVIDER_UNAVAILABLE})
UNIVERSE_UNAVAILABLE = "UNIVERSE_UNAVAILABLE"
PLAN_STATE_CORRUPT = "PLAN_STATE_CORRUPT"


class ConfigError(ValueError):
    pass


class PacedAdapter:
    """Serial pacing between provider requests (no concurrency); wraps any capture adapter."""

    def __init__(self, inner, pause, sleep):
        self.inner, self.pause, self.sleep = inner, pause, sleep
        self.name = inner.name
        self.requests = 0

    def preflight(self):
        return self.inner.preflight()

    def fetch(self, *args):
        if self.requests and self.pause:
            self.sleep(self.pause)
        self.requests += 1
        return self.inner.fetch(*args)


class ProductionSources:
    """Angel instrument master shared by the universe and the provider: one download per process."""

    def __init__(self):
        self._master = None

    @property
    def master(self):
        if self._master is None:
            from app.data.providers.angel_instrument_master import AngelInstrumentMaster
            self._master = AngelInstrumentMaster()
        return self._master

    def universe(self, clock):
        """Freshness is judged by UniverseService against ``clock()`` read after the master snapshot is retrieved."""
        from app.data.universe import AngelUniverseProvider, UniverseService
        return UniverseService(AngelUniverseProvider(self.master), clock=clock).load(mode="LIVE")

    def adapter(self, provider, benchmarks):
        if provider not in BROAD_CAPTURE_PROVIDERS:
            raise ConfigError("broad capture production provider must be ANGEL_ONE")
        try:
            from app.data.providers.angel_one import AngelOneProvider
            return MarketDataProviderAdapter(AngelOneProvider(instrument_master=self.master), name=provider,
                                             benchmarks=benchmarks)
        except Exception:
            return UnavailableProvider(provider)


def _bounded_float(name, maximum=MAX_PAUSE_SECONDS):
    def parse(value):
        try:
            number = float(value)
        except ValueError:
            raise argparse.ArgumentTypeError("must be a number") from None
        if not math.isfinite(number) or number < 0 or number > maximum:
            raise argparse.ArgumentTypeError(f"{name} must be a finite number between 0 and {maximum:g}")
        return number
    return parse


def _bounded_int(name, minimum=1, maximum=None):
    def parse(value):
        try:
            number = int(value)
        except ValueError:
            raise argparse.ArgumentTypeError("must be an integer") from None
        if number < minimum or (maximum is not None and number > maximum):
            raise argparse.ArgumentTypeError(f"{name} must be between {minimum} and {maximum}" if maximum is not None
                                             else f"{name} must be >= {minimum}")
        return number
    return parse


def build_parser():
    parser = argparse.ArgumentParser(description="Capture the latest completed session for the current NSE "
                                                 "cash-equity universe in resumable batches.")
    parser.add_argument("--provider", required=True, help="Production broad capture provider (ANGEL_ONE)")
    parser.add_argument("--batch-size", type=_bounded_int("batch size", 1, MAX_BATCH_SIZE), default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--benchmarks", default="^NSEI", help="Comma-separated mapped index tickers, kept separate")
    parser.add_argument("--limit", type=_bounded_int("limit"), help="First N eligible symbols: explicit LIMITED test plan")
    parser.add_argument("--plan-only", action="store_true", help="Build and print the plan; write and fetch nothing")
    parser.add_argument("--max-batches", type=_bounded_int("max batches"),
                        help="Stop after attempting this many batches with pending symbols (resume later)")
    parser.add_argument("--sleep-between-symbols", type=_bounded_float("sleep between symbols"),
                        default=DEFAULT_SLEEP_BETWEEN_SYMBOLS)
    parser.add_argument("--sleep-between-batches", type=_bounded_float("sleep between batches"),
                        default=DEFAULT_SLEEP_BETWEEN_BATCHES)
    parser.add_argument("--max-attempts", type=_bounded_int("max attempts", 1, MAX_ATTEMPTS_LIMIT),
                        default=DEFAULT_MAX_ATTEMPTS, help="Attempts per symbol per run for transient failures")
    parser.add_argument("--retry-backoff-seconds", type=_bounded_float("retry backoff"), default=DEFAULT_RETRY_BACKOFF)
    parser.add_argument("--archive-root", default=DEFAULT_ROOT)
    parser.add_argument("--exchange", default="NSE")
    parser.add_argument("--session-date", help="Must equal the latest completed session; default resolves it")
    parser.add_argument("--settlement-minutes", type=settlement_minutes,
                        default=MIN_VERIFIED_SETTLEMENT_DELAY.total_seconds() / 60,
                        help="Delay after the verified close; may only be raised above the 60 minute minimum")
    parser.add_argument("--output-missing", help="Write missing plan symbols (plan order, one per line) to FILE")
    parser.add_argument("--missing-sample", type=_bounded_int("missing sample", 0, 1000), default=DEFAULT_MISSING_SAMPLE)
    parser.add_argument("--ops-log", help="Append one JSON line per invocation (no provider payloads or secrets)")
    return parser


def request_from_args(args, session_date):
    try:
        return plan_request(exchange=args.exchange, session_date=session_date, provider=args.provider,
                            benchmarks=args.benchmarks.split(","), batch_size=args.batch_size, limit=args.limit,
                            settlement_minutes=args.settlement_minutes)
    except ValueError as error:
        raise ConfigError(str(error)) from None


def validate_args(args):
    request_from_args(args, "1970-01-01")


class BroadCapture:
    def __init__(self, store, args, *, adapter_factory, universe_loader, clock=None, sleep=time.sleep):
        self.store, self.args = store, args
        self.adapter_factory, self.universe_loader = adapter_factory, universe_loader
        self.clock = clock or utc_now
        self.sleep = sleep
        self.delay = timedelta(minutes=args.settlement_minutes)

    def now(self):
        return utc(self.clock())

    # -- plan selection --------------------------------------------------------------------------------------
    def select_plan(self, plans, session, close, next_open):
        request = request_from_args(self.args, session.isoformat())
        active, _ = plans.active()
        if active is not None and active.request_key() == request_key(request):
            return active, {"action": "RESUMED_FROZEN_PLAN", "universe_recomputed": False}
        snapshot = self.universe_loader(self.now)
        universe = capture_universe(snapshot)
        plan = build_plan(request, universe, session_close=close, capture_window_closes_at=next_open,
                          created_at=self.now())
        if active is not None and active.plan_hash == plan.plan_hash:
            return active, {"action": "RESUMED_FROZEN_PLAN", "universe_recomputed": True}
        entry = plans.activate(plan, at=self.now(), reason="CREATED" if active is None else "SETTINGS_CHANGED")
        return plan, {"action": "CREATED" if active is None else "NEW_REVISION", "universe_recomputed": True,
                      "revision": entry["revision"], "superseded_plan_hash": entry["superseded_plan_hash"]}

    # -- capture ---------------------------------------------------------------------------------------------
    def record(self, checkpoint, receipt, label, attempt):
        at = self.now().isoformat()
        for result in receipt.results:
            entry = checkpoint["symbols"].get(result.symbol) or {"attempts": 0, "first_attempt_at": at}
            entry.update(attempts=entry["attempts"] + 1, last_outcome=result.outcome.value, last_reason=result.reason,
                         last_batch=label, last_attempt_at=at, provider=receipt.primary_provider,
                         last_run_attempt=attempt)
            checkpoint["symbols"][result.symbol] = entry

    def capture_group(self, plan, plans, checkpoint, adapter, symbols, label):
        """Bounded attempts for one batch; returns systemic reasons (empty = continue)."""
        remaining, attempt = list(symbols), 0
        deadline = utc(plan.capture_window_closes_at)
        while remaining:
            attempt += 1
            if self.now() >= deadline:
                return [CaptureReason.CAPTURE_WINDOW_EXPIRED]
            try:
                self.store.manifests()  # cheap per-batch integrity check of the append-only manifest chain
            except ArchiveCorruptionError:
                return [CaptureReason.ARCHIVE_CORRUPT]
            try:
                receipt = DailyBarCapture(self.store, [adapter], exchange=plan.exchange, clock=self.clock,
                                          settlement_delay=self.delay,
                                          receipt_root=plans.receipt_root(plan.plan_hash)).run(
                    remaining, session_date=plan.session_date)
            except ArchiveCorruptionError:
                return [CaptureReason.ARCHIVE_CORRUPT]
            except Exception as error:
                return [f"{CaptureReason.INTERNAL_ERROR}:{type(error).__name__}"]
            self.record(checkpoint, receipt, label, attempt)
            checkpoint["updated_at"] = self.now().isoformat()
            plans.save_checkpoint(checkpoint)
            self.receipts.append(receipt)
            systemic = [r for r in receipt.systemic_reasons if r != CaptureReason.PROVIDER_WIDE_FAILURE]
            if systemic:
                return systemic
            retryable = [r.symbol for r in receipt.results
                         if r.outcome == Outcome.UNAVAILABLE and r.reason in RETRYABLE_REASONS]
            if not retryable:
                return []
            if attempt >= self.args.max_attempts:
                return list(receipt.systemic_reasons)  # provider still wholly unavailable => systemic stop
            self.sleep(min(self.args.retry_backoff_seconds * 2 ** (attempt - 1), MAX_PAUSE_SECONDS))
            remaining = retryable
        return []

    def capture_plan(self, plan, plans, checkpoint, adapter, invocation):
        """Benchmarks first, then batches in plan order; pending = not yet archived (archive truth)."""
        attempted = 0
        pending = [b for b in plan.benchmarks
                   if b not in archived_symbols(self.store, [b], plan.session_date, plan.provider)]
        if pending:
            invocation["batches_attempted"].append("BENCHMARKS")
            systemic = self.capture_group(plan, plans, checkpoint, adapter, pending, "BENCHMARKS")
            if systemic:
                return "SYSTEMIC_FAILURE", systemic
        for index, batch in enumerate(plan.batches):
            captured = archived_symbols(self.store, batch, plan.session_date, plan.provider)
            pending = [s for s in batch if s not in captured]
            if not pending:
                continue
            if self.args.max_batches is not None and attempted >= self.args.max_batches:
                return "MAX_BATCHES_REACHED", []
            if attempted and self.args.sleep_between_batches:
                self.sleep(self.args.sleep_between_batches)
            attempted += 1
            invocation["batches_attempted"].append(index)
            systemic = self.capture_group(plan, plans, checkpoint, adapter, pending, index)
            if systemic:
                return "SYSTEMIC_FAILURE", systemic
        return None, []

    def run(self):
        started = self.now()
        self.receipts = []
        summary = {"event": "broad_daily_bar_capture", "provider": self.args.provider.strip().upper(),
                   "exchange": self.args.exchange.strip().upper(), "archive_root": str(self.store.root)}
        try:
            self.store.verify()
        except ArchiveCorruptionError:
            return dict(summary, outcome="ARCHIVE_CORRUPT", systemic_reasons=[CaptureReason.ARCHIVE_CORRUPT]), EXIT_CORRUPT
        try:
            session, close, next_open, _ = resolve_session(summary["exchange"], started, self.args.session_date,
                                                           self.delay)
        except SystemicFailure as error:
            return dict(summary, outcome="BLOCKED", systemic_reasons=[error.reason]), EXIT_BLOCKED
        plans = SessionPlanStore(self.store.root, summary["exchange"], session.isoformat())
        try:
            plan, selection = self.select_plan(plans, session, close, next_open)
            checkpoint = plans.load_checkpoint(plan.plan_hash)
        except PlanCorruptionError as error:
            return dict(summary, outcome=PLAN_STATE_CORRUPT, session_date=session.isoformat(),
                        systemic_reasons=[PLAN_STATE_CORRUPT], detail=str(error)), EXIT_CORRUPT
        except UniverseUnavailable as error:
            return dict(summary, outcome="BLOCKED", session_date=session.isoformat(),
                        systemic_reasons=[UNIVERSE_UNAVAILABLE], detail=error.reason), EXIT_BLOCKED
        notes = []
        if checkpoint is None:
            if plans.receipt_root(plan.plan_hash).exists():
                notes.append("CHECKPOINT_MISSING_RECONSTRUCTED_FROM_ARCHIVE")
            checkpoint = new_checkpoint(plan)
        before, _, _ = coverage(self.store, plan, checkpoint)
        interrupted = [i["started_at"] for i in checkpoint["invocations"] if i["outcome"] == "IN_PROGRESS"]
        invocation = {"started_at": started.isoformat(), "finished_at": None, "outcome": "IN_PROGRESS",
                      "systemic_reasons": [], "stop_reason": None, "batches_attempted": []}
        for item in checkpoint["invocations"]:
            if item["outcome"] == "IN_PROGRESS":
                item.update(outcome="INTERRUPTED")
        checkpoint["invocations"].append(invocation)
        plans.save_checkpoint(checkpoint)
        adapter = PacedAdapter(self.adapter_factory(plan.provider, DEFAULT_BENCHMARKS | set(plan.benchmarks)),
                               self.args.sleep_between_symbols, self.sleep)
        systemic, stop = [], None
        try:
            stop, systemic = self.capture_plan(plan, plans, checkpoint, adapter, invocation)
            report, missing, completed = coverage(self.store, plan, checkpoint)
        except ArchiveCorruptionError:
            invocation.update(finished_at=self.now().isoformat(), outcome="ARCHIVE_CORRUPT",
                              systemic_reasons=[CaptureReason.ARCHIVE_CORRUPT], stop_reason="SYSTEMIC_FAILURE")
            plans.save_checkpoint(checkpoint)
            return dict(summary, outcome="ARCHIVE_CORRUPT", session_date=plan.session_date,
                        systemic_reasons=[CaptureReason.ARCHIVE_CORRUPT], plan=plan_summary(plan, plans)), EXIT_CORRUPT
        checkpoint["completed_batches"] = completed
        if systemic:
            outcome = "ARCHIVE_CORRUPT" if CaptureReason.ARCHIVE_CORRUPT in systemic else "BLOCKED"
            code = EXIT_CORRUPT if CaptureReason.ARCHIVE_CORRUPT in systemic else EXIT_BLOCKED
            stop = "SYSTEMIC_FAILURE"
        elif report["complete"]:
            outcome = "COMPLETED" if report["broad_universe_complete"] else "LIMITED_PLAN_COMPLETED"
            code = EXIT_COMPLETED
        else:
            outcome, code = "PARTIAL", EXIT_PARTIAL
        finished = self.now()
        invocation.update(finished_at=finished.isoformat(), outcome=outcome, systemic_reasons=list(systemic),
                          stop_reason=stop)
        checkpoint["updated_at"] = finished.isoformat()
        plans.save_checkpoint(checkpoint)
        run_counts = {o.value: 0 for o in Outcome}
        for receipt in self.receipts:
            for result in receipt.results:
                run_counts[result.outcome.value] += 1
        summary.update(outcome=outcome, session_date=plan.session_date, systemic_reasons=list(systemic),
            stop_reason=stop, plan=plan_summary(plan, plans), plan_selection=selection,
            coverage=report, coverage_before_run=before["verified_archived"],
            already_archived_skipped=before["verified_archived"], this_run_outcome_counts=run_counts,
            capture_runs=len(self.receipts), batches_attempted=invocation["batches_attempted"],
            interrupted_invocations_detected=interrupted, notes=notes,
            missing_sample=missing[:self.args.missing_sample],
            elapsed_seconds=round((finished - started).total_seconds(), 3))
        if self.args.output_missing:
            summary["missing_file"] = write_missing(self.args.output_missing, missing)
        return summary, code


def plan_summary(plan, plans=None):
    value = {"plan_hash": plan.plan_hash, "plan_kind": plan.plan_kind, "limit": plan.limit,
             "universe_labels": list(plan.universe_labels), "universe_source": plan.universe_source,
             "universe_hash": plan.universe_hash, "universe_policy_version": plan.universe_policy_version,
             "universe_size": plan.eligible_count, "symbol_count": len(plan.symbols), "symbols_hash": plan.symbols_hash,
             "batch_size": plan.batch_size, "batch_count": plan.batch_count, "benchmarks": list(plan.benchmarks),
             "provider": plan.provider, "session_date": plan.session_date,
             "capture_window_closes_at": plan.capture_window_closes_at, "created_at": plan.created_at,
             "capture_policy_version": plan.capture_policy_version, "excluded_counts": plan.excluded_counts,
             "first_symbols": list(plan.symbols[:5])}
    if plans is not None:
        value["manifest"] = str(plans.plan_path(plan.plan_hash))
    return value


def plan_only(args, *, universe_loader, clock=None):
    """Dry run: resolves the target session and plan identity; no lock, no fetch, no file writes."""
    from .capture_status import calendar_readiness
    def read_clock():
        return utc((clock or utc_now)())

    now = read_clock()
    exchange = args.exchange.strip().upper()
    delay = timedelta(minutes=args.settlement_minutes)
    summary = {"event": "broad_daily_bar_capture_plan_only", "writes": "NONE", "provider": args.provider.strip().upper()}
    try:
        session, close, next_open, _ = resolve_session(exchange, now, args.session_date, delay)
        summary.update(capturable_now=True, not_capturable_reason=None)
    except SystemicFailure as error:
        summary.update(capturable_now=False, not_capturable_reason=error.reason)
        from datetime import date as _date
        from app.data.calendar_service import get_next_trading_day
        from app.technical_v2.bars import session_bounds
        session, reason = calendar_readiness(exchange, now)
        if args.session_date:
            session = _date.fromisoformat(args.session_date)
        if session is None:
            return dict(summary, outcome="BLOCKED", systemic_reasons=[reason]), EXIT_BLOCKED
        try:
            _, close = session_bounds(session, exchange)
            next_open, _ = session_bounds(get_next_trading_day(session, exchange), exchange)
        except ValueError:
            return dict(summary, outcome="BLOCKED", systemic_reasons=[error.reason]), EXIT_BLOCKED
        close, next_open = close.to_pydatetime(), next_open.to_pydatetime()
    request = request_from_args(args, session.isoformat())
    try:
        universe = capture_universe(universe_loader(read_clock))
        plan = build_plan(request, universe, session_close=close, capture_window_closes_at=next_open,
                          created_at=read_clock())
    except UniverseUnavailable as error:
        return dict(summary, outcome="BLOCKED", systemic_reasons=[UNIVERSE_UNAVAILABLE], detail=error.reason), EXIT_BLOCKED
    plans = SessionPlanStore(args.archive_root, exchange, session.isoformat())
    try:
        active, _ = plans.active()
    except PlanCorruptionError as error:
        return dict(summary, outcome=PLAN_STATE_CORRUPT, systemic_reasons=[PLAN_STATE_CORRUPT],
                    detail=str(error)), EXIT_CORRUPT
    if active is None:
        would = "CREATE"
    elif active.request_key() == plan.request_key():
        would = "RESUME_FROZEN_PLAN"
    else:
        would = "NEW_REVISION"
    summary.update(outcome="PLAN_ONLY", session_date=session.isoformat(), plan=plan_summary(plan),
                   would=would, active_plan_hash=active.plan_hash if active else None)
    return summary, EXIT_COMPLETED


def main(argv=None, *, sources=None, clock=None, sleep=time.sleep):
    args = build_parser().parse_args(argv)
    started = datetime.now(timezone.utc)
    summary = {"event": "broad_daily_bar_capture", "started_at": started.isoformat(),
               "archive_root": str(args.archive_root), "provider": args.provider.strip().upper()}
    sources = sources or ProductionSources()
    try:
        validate_args(args)
        if args.plan_only:
            result, code = plan_only(args, universe_loader=sources.universe, clock=clock)
            summary.update(result)
        else:
            purpose = f"broad-daily-bar-capture:{args.exchange.strip().upper()}"
            with ArchiveLock(args.archive_root, purpose=purpose) as lock:
                result, code = BroadCapture(ArchiveStore(args.archive_root), args, adapter_factory=sources.adapter,
                                            universe_loader=sources.universe, clock=clock, sleep=sleep).run()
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
    print(json.dumps(summary, indent=2, sort_keys=True, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
