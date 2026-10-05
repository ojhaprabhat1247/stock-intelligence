"""Deterministic offline orchestration. Finish/freeze replay before any labels."""
from datetime import datetime, timezone
from pathlib import Path
import json
import subprocess

from .archives import ArchiveError, prepare_context, universe_at
from .evaluator import evaluate_snapshot, prediction_ranks
from .labels import build_labels
from .metrics import aggregate_metrics
from .models import (BacktestRun, FailurePhase, ForwardOutcome, ReplayFailure, canonical, digest, utc)
from .policy import LABEL_POLICY
from .replay import engine_versions, replay
from .storage import RunStorage


def code_identity():
    root = Path(__file__).resolve().parents[2]
    try:
        commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, stderr=subprocess.DEVNULL).decode().strip()
    except (OSError, subprocess.CalledProcessError):
        commit = "UNAVAILABLE"
    # Git commit alone cannot identify an uncommitted research implementation.
    content = {str(p.relative_to(root)).replace("\\", "/"): digest(p.read_text(encoding="utf-8"))
        for p in sorted((root / "app").rglob("*.py"))}
    return {"git_commit": commit, "app_source_hash": digest(content)}


def run_backtest(request, features, outcomes, *, output_root, labels_as_of, policy=LABEL_POLICY, resume=False):
    labels_as_of = utc(labels_as_of)
    if labels_as_of < max(request.evaluation_times):
        raise ValueError("Label observation time must follow the evaluation schedule")
    universe_events, failures, assumptions = [], [], []
    for at in request.evaluation_times:
        try:
            symbols, metadata = universe_at(request, at)
            universe_events.extend((symbol, at) for symbol in symbols)
            assumptions.append({"evaluation_time": at, **metadata})
        except Exception as error:
            failures.append(ReplayFailure("*", at, FailurePhase.UNIVERSE,
                str(error) if isinstance(error, ArchiveError) else type(error).__name__))
    from app.technical_v2 import bars as bar_rules
    calendar_years = {at.year + offset for at in request.evaluation_times for offset in (-1, 0, 1)}
    calendar_state = {str(year): digest(bar_rules.get_calendar(request.exchange, year)) for year in sorted(calendar_years)}
    configuration = {"request": request, "label_policy": policy, "labels_as_of": labels_as_of,
        "code": code_identity(), "engine_versions": engine_versions(),
        "calendar_state": calendar_state,
        "feature_sources": features.identity(), "outcome_sources": outcomes.identity() if outcomes else {}}
    manifest = {"run_id": request.run_id, "created_at": datetime.now(timezone.utc),
        "configuration_hash": digest(configuration), "configuration": configuration,
        "universe_mode": request.universe_mode.value, "symbols": sorted({s for s, _ in universe_events}) or request.symbols,
        "evaluation_date_range": [min(request.evaluation_times), max(request.evaluation_times)],
        "evaluation_schedule": request.evaluation_times, "horizons": policy.horizons,
        "label_policy_version": policy.version, "model_engine_versions": engine_versions(),
        "provider_data_source_versions": features.identity(), "membership_schedule": assumptions,
        "survivorship_status": sorted({a["survivorship_status"] for a in assumptions}) or ["UNVERIFIED_UNIVERSE_UNAVAILABLE"],
        "revision_history_status": "ONLY_ATTESTED_ARCHIVED_VERSIONS_ADMITTED; ABSENT_CHANNELS_UNAVAILABLE",
        "point_in_time_assumptions": ["COMPLETED_AND_OBSERVED_AND_AVAILABLE_BY_T", "NO_CURRENT_FUNDAMENTAL_SERVICE",
            "ARCHIVED_REVISIONS_REQUIRED", "NO_IMPLICIT_CURRENT_UNIVERSE", "PREDICTIONS_FROZEN_BEFORE_OUTCOME_LOAD"],
        "known_limitations": ["NO_FILL_SIMULATOR_OR_TRADING_PNL", "EXPLICIT_LIST_NOT_SURVIVORSHIP_FREE",
            "NO_PROBABILITY_CALIBRATION_OR_POLICY_TUNING", "CALENDAR_REVISION_HISTORY_NOT_ARCHIVED",
            "PRICE_RETURNS_NOT_DIVIDEND_TOTAL_RETURNS", "OVERLAPPING_HORIZONS_ARE_DEPENDENT_SAMPLES",
            "FORECAST_V1_HISTORICAL_BUSINESS_SECTOR_AND_VALUATION_EXCLUSIONS_PRESERVED",
            "NEWS_AND_CATALYST_ARCHIVE_ADAPTERS_NOT_IMPLEMENTED"], "status": "RUNNING"}
    storage = RunStorage(output_root, request.run_id)
    manifest = storage.initialize(manifest, resume=resume)
    # Cache one immutable panel per symbol; benchmarks are shared across dates.
    for symbol in features.identity()["bars"]:
        storage.cache_archive(features.bars(symbol))
    snapshots = list(storage.snapshots())
    by_event = {(s.payload()["symbol"], utc(s.payload()["evaluation_time"])): s for s in snapshots}
    if len(by_event) != len(snapshots) or not set(by_event).issubset(universe_events):
        raise ValueError("Duplicate/unexpected persisted replay events")
    if resume:
        for snapshot in snapshots:
            for f in snapshot.payload().get("replay_failures", ()):
                failures.append(ReplayFailure(f["symbol"], utc(f["evaluation_time"]), FailurePhase(f["phase"]), f["reason"], f["fatal"]))
    for symbol, at in sorted(universe_events, key=lambda event: (event[1], event[0])):
        if (symbol, at) in by_event:
            continue
        try:
            context = prepare_context(request, symbol, at, features)
            storage.write_context(context)
            result = replay(context)
            failures.extend(result.failures)
            if result.snapshot:
                storage.append_snapshot(result.snapshot)
                snapshots.append(result.snapshot)
        except Exception as error:
            failures.append(ReplayFailure(symbol, at, FailurePhase.MARKET_DATA,
                str(error) if isinstance(error, ArchiveError) else type(error).__name__))
    # Hard orchestration boundary: every successful prediction is now on disk.
    # Future prices are first loaded below, through a separate capability.
    labels, records, missed, false_positives = [], [], [], []
    ranks = prediction_ranks(snapshots)
    for snapshot in sorted(snapshots, key=lambda s: (s.payload()["evaluation_time"], s.payload()["symbol"])):
        p = snapshot.payload()
        try:
            if outcomes is None:
                raise ArchiveError("OUTCOME_ARCHIVE_UNAVAILABLE")
            event_labels = build_labels(snapshot, outcomes, as_of=labels_as_of, benchmark=request.benchmark, policy=policy)
        except Exception as error:
            reason = str(error) if isinstance(error, ArchiveError) else type(error).__name__
            failures.append(ReplayFailure(p["symbol"], utc(p["evaluation_time"]), FailurePhase.LABEL, reason, False))
            event_labels = tuple(ForwardOutcome(snapshot.snapshot_id, p["symbol"], utc(p["evaluation_time"]),
                h.name, policy.version, reason="LABEL_ERROR:" + reason, sessions=h.sessions) for h in policy.horizons)
        labels.extend(event_labels)
        for label in event_labels:
            try:
                rank, size = ranks[snapshot.snapshot_id]
                record, miss, false = evaluate_snapshot(snapshot, label, rank=rank, cohort_size=size, policy=policy)
                records.append(record)
                if miss:
                    missed.append(miss)
                if false:
                    false_positives.append(false)
            except Exception as error:
                failures.append(ReplayFailure(p["symbol"], utc(p["evaluation_time"]), FailurePhase.EVALUATION, type(error).__name__, False))
    metrics = aggregate_metrics(records, failures, requested_events=len(universe_events), snapshot_count=len(snapshots), policy=policy)
    for name, rows in (("forward_labels.jsonl", labels), ("evaluation_records.jsonl", records),
            ("missed_winners.jsonl", missed), ("false_positives.jsonl", false_positives), ("failures.jsonl", failures)):
        storage.write_jsonl(name, rows)
    if not (storage.directory / "replay_snapshots.jsonl").exists():
        storage.write_jsonl("replay_snapshots.jsonl", ())
    storage.write_json("aggregate_metrics.json", metrics.payload())
    manifest.update(status="COMPLETED", replay_snapshot_count=len(snapshots), forward_label_count=len(labels),
        available_forward_label_count=sum(l.status == "AVAILABLE" for l in labels), failure_count=len(failures),
        missed_winner_count=len(missed), false_positive_count=len(false_positives))
    storage.write_json("manifest.json", manifest)
    from .reports import write_run_report
    write_run_report(storage.directory, manifest, metrics.payload())
    return BacktestRun(request.run_id, str(storage.directory), len(snapshots), len(labels), len(failures), metrics)


def load_feature_bundle(bundle):
    """FeatureArchive from a --features JSON bundle; tagged bar archive kinds are restored."""
    from .archives import FeatureArchive
    from .storage import bar_archive_from_payload
    from app.fundamentals.models import FundamentalHistory, FinancialPeriod
    histories = []
    for h in bundle.get("fundamentals", ()):
        h = dict(h)
        for name in ("annual", "quarterly"):
            h[name] = tuple(FinancialPeriod(**p) for p in h.get(name, ()))
        histories.append(FundamentalHistory(**h))
    return FeatureArchive(tuple(bar_archive_from_payload(b) for b in bundle["bars"]),
        fundamentals=histories, sectors=bundle.get("sectors", ()))


def main():
    """Offline JSON configuration entry point. No provider or service creation."""
    import argparse
    from .labels import OutcomeStore
    from .models import ReplayRequest, MembershipSnapshot
    from .storage import bar_archive_from_payload
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True, type=Path)
    parser.add_argument("--features", required=True, type=Path, help="JSON bundle of BarArchive objects and optional archived fundamentals/sectors")
    parser.add_argument("--outcomes", type=Path, help="Separate JSON bundle of label BarArchive objects")
    parser.add_argument("--output-root", required=True, type=Path)
    parser.add_argument("--labels-as-of", required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    raw = json.loads(args.request.read_text(encoding="utf-8"))
    raw["membership"] = tuple(MembershipSnapshot(**m) for m in raw.get("membership", ()))
    request = ReplayRequest(**raw)
    features = load_feature_bundle(json.loads(args.features.read_text(encoding="utf-8")))
    outcomes = OutcomeStore(tuple(bar_archive_from_payload(b) for b in json.loads(args.outcomes.read_text(encoding="utf-8"))["bars"])) if args.outcomes else None
    run = run_backtest(request, features, outcomes, output_root=args.output_root,
        labels_as_of=utc(args.labels_as_of), resume=args.resume)
    print(canonical({"run_id": run.run_id, "directory": run.directory, "snapshots": run.snapshot_count,
        "labels": run.label_count, "failures": run.failure_count}))


if __name__ == "__main__":
    main()
