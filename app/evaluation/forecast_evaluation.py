"""Evaluate persisted strict replay artifacts offline; no providers or production writes."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from app.backtesting.models import EvaluationWindow, ForwardOutcome, TimeSplit, WalkForwardFold, canonical, digest, utc
from app.backtesting.policy import HorizonPolicy, LabelPolicy
from app.backtesting.storage import RunStorage
from .dataset import build_dataset
from .policy import EvaluationPolicy
from .report import evaluate, evaluate_walk_forward


def load_split(raw):
    return TimeSplit(**{name: EvaluationWindow(**raw[name]) for name in ("train", "validation", "test")})


def load_run(directory, *, as_of=None):
    directory = Path(directory).resolve()
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("status") != "COMPLETED":
        raise ValueError("Completed replay run required")
    configuration = manifest["configuration"]
    if manifest["configuration_hash"] != digest(configuration):
        raise ValueError("Replay configuration checksum mismatch")
    policy_raw = dict(configuration["label_policy"])
    policy_raw["horizons"] = tuple(HorizonPolicy(**h) for h in policy_raw["horizons"])
    label_policy = LabelPolicy(**policy_raw)
    snapshots = tuple(RunStorage(directory.parent, directory.name).snapshots())
    labels = tuple(ForwardOutcome(**json.loads(line)) for line in
        (directory / "forward_labels.jsonl").read_text(encoding="utf-8").splitlines() if line.strip())
    if len(snapshots) != manifest["replay_snapshot_count"] or len(labels) != manifest["forward_label_count"]:
        raise ValueError("Replay artifact counts mismatch")
    dataset = build_dataset(snapshots, labels, as_of=as_of or configuration["labels_as_of"],
        label_policy=label_policy, source_identity={"run_id": manifest["run_id"],
            "configuration_hash": manifest["configuration_hash"], "code": configuration["code"]})
    return dataset, label_policy, manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-directory", required=True, type=Path)
    parser.add_argument("--as-of", help="Availability cutoff; defaults to persisted labels_as_of")
    parser.add_argument("--horizon", choices=("short_term", "medium_term", "long_term"))
    temporal = parser.add_mutually_exclusive_group()
    temporal.add_argument("--split", type=Path, help="JSON purged TRAIN/VALIDATION/TEST windows")
    temporal.add_argument("--folds", type=Path, help="JSON list of existing WalkForwardFold contracts")
    parser.add_argument("--min-samples", type=int, default=100)
    parser.add_argument("--low-sample-floor", type=int, default=20)
    parser.add_argument("--bins", type=int, default=10)
    parser.add_argument("--candidate", choices=("platt",))
    parser.add_argument("--target", choices=("UPSIDE", "NEUTRAL", "DOWNSIDE"), default="UPSIDE")
    parser.add_argument("--format", choices=("json",), default="json")
    parser.add_argument("--output", type=Path, help="Separate new research JSON artifact; refuses overwrites")
    parser.add_argument("--generated-at", help="Explicit timestamp for byte-identical reruns")
    args = parser.parse_args(argv)
    try:
        policy = EvaluationPolicy(min_samples=args.min_samples, low_sample_floor=args.low_sample_floor, bins=args.bins)
        dataset, label_policy, manifest = load_run(args.run_directory, as_of=args.as_of)
        options = dict(generated_at=utc(args.generated_at) if args.generated_at else datetime.now(timezone.utc),
            policy=policy, label_policy=label_policy, horizon=args.horizon, candidate=args.candidate, target=args.target)
        if args.folds:
            folds = tuple(WalkForwardFold(f["index"], load_split(f["split"]), utc(f["policy_frozen_at"]))
                for f in json.loads(args.folds.read_text(encoding="utf-8")))
            report = evaluate_walk_forward(dataset, folds, **options)
        else:
            split = load_split(json.loads(args.split.read_text(encoding="utf-8"))) if args.split else None
            report = evaluate(dataset, split=split, **options)
        report["replay_failure_count"] = manifest["failure_count"]
        report["replay_snapshot_count"] = manifest["replay_snapshot_count"]
        # Exact requested event denominator comes from the existing runner, which
        # resolves changing PIT universe membership before producing snapshots.
        aggregate_path = args.run_directory / "aggregate_metrics.json"
        aggregate = json.loads(aggregate_path.read_text(encoding="utf-8")) if aggregate_path.exists() else {}
        requested = aggregate.get("requested_events")
        report["requested_forecast_events"] = requested
        report["replay_coverage"] = manifest["replay_snapshot_count"] / requested if requested else None
        failure_path = args.run_directory / "failures.jsonl"
        failures = [json.loads(line) for line in failure_path.read_text(encoding="utf-8").splitlines() if line.strip()] if failure_path.exists() else []
        report["replay_failure_reasons"] = sorted({f["reason"] for f in failures})
        if "folds" not in report:
            report["result_fingerprint"] = digest({k: v for k, v in report.items() if k not in ("generated_at", "result_fingerprint")})
        data = canonical(report) + "\n"
        if args.output:
            target = args.output.resolve()
            if target == args.run_directory.resolve() or args.run_directory.resolve() in target.parents:
                raise ValueError("Output must be outside immutable replay run directory")
            with target.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(data)
        else:
            print(data, end="")
    except (ValueError, TypeError, KeyError, OSError) as error:
        parser.error(str(error))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
