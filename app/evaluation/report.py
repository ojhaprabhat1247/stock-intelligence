"""Deterministic reports and research comparisons, without production write paths."""
from dataclasses import replace
import json
from pathlib import Path
from statistics import mean

from app.backtesting.metrics import PROBABILITY_KEYS, forecast_metrics, ratio
from app.backtesting.models import digest, utc, validate_folds
from app.backtesting.policy import CLASSES, LABEL_POLICY
from .calibration import fit_platt
from .dataset import exclusion_counts
from .metrics import binary_metrics, confusion
from .policy import EvaluationPolicy
from .temporal import partition


def _summary(rows, eligible_count, policy, label_policy, baseline_rows=()):
    output = {"sample_count": len(rows), "sample_state": policy.sample_state(len(rows)),
        "eligible_forecast_count": eligible_count, "coverage": ratio(len(rows), eligible_count),
        "probability_target": "FORWARD_RETURN_OUTSIDE_FROZEN_FORECAST_NEUTRAL_BAND",
        "multiclass": forecast_metrics([{**r, "outcome": {**r["outcome"], "realized_class": r["forecast_target_class"]}} for r in rows], replace(label_policy, calibration_bins=policy.bins,
                                                     log_loss_floor=policy.log_loss_floor)), "binary_by_class": {}}
    for target, key in zip(CLASSES, PROBABILITY_KEYS):
        baseline = mean(int(r["forecast_target_class"] == target) for r in baseline_rows) if baseline_rows else None
        output["binary_by_class"][target] = binary_metrics(
            [r["prediction"]["probabilities"][key] for r in rows],
            [int(r["forecast_target_class"] == target) for r in rows], policy=policy, baseline_probability=baseline)
    # Reuse existing multiclass scores; render all reliability curves through
    # the binary implementation so configurable boundaries share one contract.
    output["multiclass"]["calibration_buckets"] = {target: metrics["calibration_buckets"]
        for target, metrics in output["binary_by_class"].items()}
    output["multiclass"]["classwise_ece"] = {target: metrics["ece"]
        for target, metrics in output["binary_by_class"].items()}
    values = [[r["prediction"]["probabilities"][key] for key in PROBABILITY_KEYS] for r in rows]
    top_metrics = binary_metrics([max(ps) for ps in values],
        [int(CLASSES[max(range(3), key=lambda i: ps[i])] == r["forecast_target_class"])
         for ps, r in zip(values, rows)], policy=policy)
    output["multiclass"]["top_label_calibration_buckets"] = top_metrics["calibration_buckets"]
    output["multiclass"]["ece_top_label"] = top_metrics["ece"]
    winners = [r for r in rows if r["outcome"]["hit"] is not None]
    ps = [r["prediction"]["probabilities"]["upside_probability"] for r in winners]
    ys = [int(r["outcome"]["hit"]) for r in winners]
    output["winner_detection"] = {"sample_count": len(winners),
        "target": "EXISTING_LABEL_POLICY_HIT_INCLUDING_EXCESS_CONDITION",
        "probability_interpretation": "UPSIDE_PROBABILITY_IS_NOT_WINNER_PROBABILITY",
        "threshold_metrics": [confusion(ps, ys, t) for t in policy.thresholds]}
    return output


def _slices(rows, policy, label_policy):
    output = {}
    for field in ("confidence", "coverage", "probability"):
        maximum = 1 if field == "probability" else 100
        groups = []
        for i in range(4 if maximum == 100 else policy.bins):
            count = 4 if maximum == 100 else policy.bins
            low, high = i * maximum / count, (i + 1) * maximum / count

            def value(r):
                return r["prediction"]["probabilities"]["upside_probability"] if maximum == 1 else r["prediction"][field]

            selected = [r for r in rows if low <= value(r) < high or i == count - 1 and value(r) == high]
            groups.append({"lower": low, "upper": high, "upper_inclusive": i == count - 1,
                           "evaluation": _summary(selected, len(selected), policy, label_policy)})
        output[field] = groups
    for field in ("sector", "regime", "discovery_state"):
        available = [r for r in rows if r["prediction"].get(field) is not None]
        output[field] = {"state": "AVAILABLE" if available else "UNAVAILABLE",
            "unavailable_count": len(rows) - len(available), "groups": {
                name: _summary([r for r in available if r["prediction"][field] == name],
                    sum(r["prediction"][field] == name for r in available), policy, label_policy)
                for name in sorted({r["prediction"][field] for r in available})}}
    # Actual forecast months, never label maturity months or today's attributes.
    months = sorted({utc(r["evaluation_time"]).strftime("%Y-%m") for r in rows})
    output["forecast_month"] = {month: _summary(
        [r for r in rows if utc(r["evaluation_time"]).strftime("%Y-%m") == month],
        sum(utc(r["evaluation_time"]).strftime("%Y-%m") == month for r in rows), policy, label_policy) for month in months}
    return output


def evaluate(dataset, *, generated_at, policy=EvaluationPolicy(), label_policy=LABEL_POLICY,
             split=None, horizon=None, candidate=None, target="UPSIDE", frozen_at=None):
    """Reproducible for identical data, policy, split and explicit generation timestamp."""
    identity = json.loads(dataset.identity_json)
    if digest(identity["label_policy"]) != digest(label_policy):
        raise ValueError("Dataset/report label policy mismatch")
    if horizon is not None and horizon not in {h.name for h in label_policy.horizons}:
        raise ValueError("Unknown report horizon")
    if candidate not in (None, "platt") or candidate is not None and split is None:
        raise ValueError("Research calibration requires explicit chronological split")
    if target not in CLASSES:
        raise ValueError("Unknown research target")
    generated_at = utc(generated_at)
    if generated_at < utc(identity["as_of"]):
        raise ValueError("Report generation precedes dataset observation")
    rows = dataset.rows()
    selected = [r for r in rows if horizon is None or r["horizon"] == horizon]
    if split is not None:
        groups, split_exclusions = partition(selected, split)
    else:
        groups, split_exclusions = {"ALL": selected}, []
    excluded = json.loads(dataset.exclusions_json)
    source_hashes = {p.name: digest(p.read_text(encoding="utf-8"))
        for p in sorted(Path(__file__).parent.glob("*.py"))}
    source_hashes["backtesting/metrics.py"] = digest(
        (Path(__file__).parents[1] / "backtesting" / "metrics.py").read_text(encoding="utf-8"))
    implementation_hash = digest(source_hashes)
    report = {"schema_version": "forecast-calibration-report-v1.0", "generated_at": generated_at,
        "evaluation_implementation_hash": implementation_hash,
        "dataset_fingerprint": dataset.fingerprint, "dataset_identity": identity,
        "forecast_versions": sorted({r["prediction"]["forecast_version"] for r in rows}),
        "forecast_policy_versions": sorted({r["prediction"]["forecast_policy_version"] for r in rows}),
        "label_policy_version": label_policy.version, "evaluation_policy": policy,
        "split_identity": digest(split) if split else "UNPARTITIONED_DESCRIPTIVE_ONLY", "split": split,
        "fit_policy": "TRAIN_ONLY_NO_SEARCH", "calibration_config": {"method": candidate, "target": target},
        "exclusion_counts": exclusion_counts(dataset), "split_exclusions": split_exclusions,
        "warnings": ["HEURISTIC_PRIORS_NOT_EMPIRICALLY_CALIBRATED", "OVERLAPPING_LABELS_ARE_DEPENDENT",
            "SYNTHETIC_VALIDATION_IS_NOT_PREDICTIVE_PROOF", "NO_PRODUCTION_CALIBRATION_AUTHORITY",
            "SUFFICIENT_COUNTS_DO_NOT_ESTABLISH_CALIBRATION", "PIT_CALENDAR_REVISION_HISTORY_NOT_ARCHIVED"],
        "horizons": {}}
    for h in label_policy.horizons:
        if horizon and h.name != horizon:
            continue
        training = [r for r in groups.get("TRAIN", ()) if r["horizon"] == h.name]
        evaluations = {}
        for name, group in groups.items():
            subset = [r for r in group if r["horizon"] == h.name]
            # Denominator includes missing/immature forecasts in this split window.
            omitted = [e for e in excluded if e["horizon"] == h.name and (split is None or
                getattr(split, name.lower()).start <= utc(e["evaluation_time"]) <= getattr(split, name.lower()).end)]
            purged = [e for e in split_exclusions if e["horizon"] == h.name and e["split"] == name]
            evaluations[name] = {"RAW_HEURISTIC_PRIOR": _summary(subset, len(subset) + len(omitted) + len(purged),
                policy, label_policy, training if name in ("VALIDATION", "TEST") else ()),
                "slices": _slices(subset, policy, label_policy)}
        artifact = None
        if candidate:
            artifact = fit_platt(dataset, split, horizon=h.name, target=target, policy=policy, frozen_at=frozen_at)
            key = PROBABILITY_KEYS[CLASSES.index(target)]
            baseline = mean(int(r["forecast_target_class"] == target) for r in training) if training else None
            for name in ("VALIDATION", "TEST"):
                subset = [r for r in groups[name] if r["horizon"] == h.name]
                evaluations[name]["RESEARCH_CALIBRATED_CANDIDATE"] = {"research_only": True,
                    "target": target, "status": artifact.status, "metrics": binary_metrics(
                        artifact.predict([r["prediction"]["probabilities"][key] for r in subset]),
                        [int(r["forecast_target_class"] == target) for r in subset],
                        policy=policy, baseline_probability=baseline) if artifact.status == "FITTED_RESEARCH_ONLY" else None}
        report["horizons"][h.name] = {"splits": evaluations, "research_candidate": artifact}
    report["status"] = "SUFFICIENT" if any(e["RAW_HEURISTIC_PRIOR"]["sample_state"] == "SUFFICIENT"
        for h in report["horizons"].values() for e in h["splits"].values()) else "INSUFFICIENT_DATA"
    # Wall clock is metadata; the result hash is stable across reruns.
    report["result_fingerprint"] = digest({k: v for k, v in report.items() if k != "generated_at"})
    return report


def evaluate_walk_forward(dataset, folds, *, generated_at, policy=EvaluationPolicy(),
                          label_policy=LABEL_POLICY, candidate=None, target="UPSIDE", horizon=None):
    folds = validate_folds(tuple(folds))
    return {"dataset_fingerprint": dataset.fingerprint, "generated_at": utc(generated_at), "folds": [
        {"index": fold.index, "policy_frozen_at": fold.policy_frozen_at,
         "evaluation": evaluate(dataset, generated_at=generated_at, policy=policy, label_policy=label_policy,
             split=fold.split, candidate=candidate, target=target, horizon=horizon,
             frozen_at=fold.policy_frozen_at if candidate else None)} for fold in folds]}
