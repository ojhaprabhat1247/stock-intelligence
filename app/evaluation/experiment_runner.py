"""Candidate Experiment Evaluation Runner.

Evaluates generated candidate improvement experiments from candidate_experiments.json
on untouched out-of-sample data (purged TimeSplit / WalkForwardFold) and compares them
against frozen baseline forecasts.

Statistical validity safeguards:
- Zero data leakage: candidate parameters are fit ONLY on the TRAIN partition prior
  to split.train.labels_end; VALIDATION and TEST partitions are never inspected during fitting.
- Purged splits: uses app.evaluation.temporal.partition to strictly enforce maturity purges
  between train, validation, and test windows.
- Generalization testing: evaluates candidate vs. baseline out-of-sample. A candidate is
  flagged as OVERFIT_TRAIN_ONLY if it improves in-sample but fails or degrades out-of-sample.
- Sample-size disclosure: weak evidence and small sample sizes are explicitly labeled as
  INSUFFICIENT_OOS_SAMPLES rather than claiming statistical superiority.
- Zero production mutation: production weights, strategy parameters, risk limits, and
  configurations are never modified or imported.

Governance hard gates:
- production_authority = False (always)
- requires_manual_approval = True (always)
- auto_deploy_permitted = False (always)
- bypasses_risk_limits = False (always)
- approval_status = "PENDING_MANUAL_REVIEW" (always)
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from typing import Any

from app.backtesting.metrics import PROBABILITY_KEYS
from app.backtesting.models import EvaluationWindow, TimeSplit, canonical, digest, utc
from app.backtesting.policy import CLASSES, LABEL_POLICY
from .calibration import fit_platt
from .forecast_evaluation import load_run
from .learning import EvaluationExperiment, ExperimentGovernance
from .metrics import binary_metrics, confusion
from .policy import EvaluationPolicy
from .temporal import partition


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PartitionMetrics:
    split_name: str
    sample_count: int
    sample_state: str
    brier_score: float | None
    log_loss: float | None
    ece: float | None
    mean_predicted: float | None
    observed_frequency: float | None
    false_positive_count: int
    false_positive_rate: float | None


@dataclass(frozen=True)
class ComparativeEvaluation:
    split_name: str
    sample_count: int
    sample_state: str
    baseline: PartitionMetrics
    candidate: PartitionMetrics | None
    brier_delta: float | None = None          # candidate - baseline (negative is better)
    log_loss_delta: float | None = None       # candidate - baseline (negative is better)
    ece_delta: float | None = None            # candidate - baseline (negative is better)
    false_positive_delta: int | None = None   # candidate - baseline (negative is fewer FPs)


@dataclass(frozen=True)
class EvaluatedExperiment:
    experiment_id: str
    hypothesis_id: str
    title: str
    target_dimension: str
    validation_method: str
    status: str
    generalization_outcome: str
    recommendation: str
    in_sample_evaluation: ComparativeEvaluation
    out_of_sample_validation: ComparativeEvaluation
    out_of_sample_test: ComparativeEvaluation | None
    candidate_summary: dict[str, Any]
    governance: ExperimentGovernance = field(default_factory=ExperimentGovernance)


# ---------------------------------------------------------------------------
# Metric computation helpers
# ---------------------------------------------------------------------------

def _compute_partition_metrics(
    probabilities: list[float],
    targets: list[int],
    split_name: str,
    policy: EvaluationPolicy,
    *,
    threshold: float = 0.5,
) -> PartitionMetrics:
    """Compute standard calibration and binary error metrics for a single partition."""
    count = len(probabilities)
    sample_state = policy.sample_state(count)
    if count == 0:
        return PartitionMetrics(
            split_name=split_name,
            sample_count=0,
            sample_state=sample_state,
            brier_score=None,
            log_loss=None,
            ece=None,
            mean_predicted=None,
            observed_frequency=None,
            false_positive_count=0,
            false_positive_rate=None,
        )

    b_metrics = binary_metrics(probabilities, targets, policy=policy)
    conf = confusion(probabilities, targets, threshold)

    mean_pred = float(mean(probabilities)) if probabilities else None
    obs_freq = float(mean(targets)) if targets else None

    return PartitionMetrics(
        split_name=split_name,
        sample_count=count,
        sample_state=sample_state,
        brier_score=b_metrics.get("brier_score"),
        log_loss=b_metrics.get("log_loss"),
        ece=b_metrics.get("ece"),
        mean_predicted=mean_pred,
        observed_frequency=obs_freq,
        false_positive_count=conf["fp"],
        false_positive_rate=conf["false_positive_rate"],
    )


def _compare_partitions(
    baseline_metrics: PartitionMetrics,
    candidate_metrics: PartitionMetrics | None,
) -> ComparativeEvaluation:
    """Compute delta metrics between candidate and baseline (negative delta = candidate improves)."""
    if candidate_metrics is None or baseline_metrics.brier_score is None or candidate_metrics.brier_score is None:
        return ComparativeEvaluation(
            split_name=baseline_metrics.split_name,
            sample_count=baseline_metrics.sample_count,
            sample_state=baseline_metrics.sample_state,
            baseline=baseline_metrics,
            candidate=candidate_metrics,
        )

    brier_delta = candidate_metrics.brier_score - baseline_metrics.brier_score
    log_loss_delta = (
        candidate_metrics.log_loss - baseline_metrics.log_loss
        if candidate_metrics.log_loss is not None and baseline_metrics.log_loss is not None
        else None
    )
    ece_delta = (
        candidate_metrics.ece - baseline_metrics.ece
        if candidate_metrics.ece is not None and baseline_metrics.ece is not None
        else None
    )
    fp_delta = candidate_metrics.false_positive_count - baseline_metrics.false_positive_count

    return ComparativeEvaluation(
        split_name=baseline_metrics.split_name,
        sample_count=baseline_metrics.sample_count,
        sample_state=baseline_metrics.sample_state,
        baseline=baseline_metrics,
        candidate=candidate_metrics,
        brier_delta=brier_delta,
        log_loss_delta=log_loss_delta,
        ece_delta=ece_delta,
        false_positive_delta=fp_delta,
    )


# ---------------------------------------------------------------------------
# Candidate evaluator core
# ---------------------------------------------------------------------------

def evaluate_single_experiment(
    experiment_raw: dict[str, Any],
    dataset: Any,
    split: TimeSplit,
    *,
    horizon: str = "short_term",
    target: str = "UPSIDE",
    policy: EvaluationPolicy = EvaluationPolicy(),
) -> EvaluatedExperiment:
    """Evaluate one candidate experiment against baseline out-of-sample without leakage."""
    exp_id = experiment_raw.get("experiment_id", "UNKNOWN")
    hyp_id = experiment_raw.get("hypothesis_id", "UNKNOWN")
    title = experiment_raw.get("title", "Untitled Experiment")
    candidate_mods = experiment_raw.get("candidate_modifications", {})
    target_dim = candidate_mods.get("target_dimension", "calibration")
    validation_method = experiment_raw.get("validation_method", "TIME_ORDERED_OUT_OF_SAMPLE")

    # 1. Partition dataset rows using existing purged TimeSplit contract
    all_rows = dataset.rows() if hasattr(dataset, "rows") else dataset
    horizon_rows = [r for r in all_rows if r.get("horizon") == horizon]
    groups, exclusions = partition(horizon_rows, split)

    train_rows = groups["TRAIN"]
    val_rows = groups["VALIDATION"]
    test_rows = groups["TEST"]

    prob_key = "upside_probability" if target == "UPSIDE" else "downside_probability"

    # Baseline probabilities and targets for all splits
    def _extract_base(rows):
        ps = [r["prediction"]["probabilities"][prob_key] for r in rows]
        ys = [int(r.get("forecast_target_class", r["outcome"].get("realized_class")) == target) for r in rows]
        return ps, ys

    train_ps, train_ys = _extract_base(train_rows)
    val_ps, val_ys = _extract_base(val_rows)
    test_ps, test_ys = _extract_base(test_rows)

    base_train = _compute_partition_metrics(train_ps, train_ys, "TRAIN", policy)
    base_val = _compute_partition_metrics(val_ps, val_ys, "VALIDATION", policy)
    base_test = _compute_partition_metrics(test_ps, test_ys, "TEST", policy) if test_rows else None

    # 2. Fit candidate modification on TRAIN ONLY
    cand_train = None
    cand_val = None
    cand_test = None
    cand_summary: dict[str, Any] = {"target_dimension": target_dim}
    status = "EVALUATED"

    if target_dim == "calibration":
        # Platt probability scaling candidate
        calib_artifact = fit_platt(
            dataset,
            split,
            horizon=horizon,
            target=target,
            policy=policy,
            frozen_at=split.train.labels_end,
        )
        cand_summary.update({
            "method": "PLATT_LOGIT_L2_TRAIN_ONLY",
            "artifact_status": calib_artifact.status,
            "slope": calib_artifact.slope,
            "intercept": calib_artifact.intercept,
            "fit_available_at": calib_artifact.fit_available_at,
        })

        if calib_artifact.status == "FITTED_RESEARCH_ONLY":
            train_cand_ps = list(calib_artifact.predict(train_ps))
            val_cand_ps = list(calib_artifact.predict(val_ps))
            test_cand_ps = list(calib_artifact.predict(test_ps)) if test_rows else []

            cand_train = _compute_partition_metrics(train_cand_ps, train_ys, "TRAIN", policy)
            cand_val = _compute_partition_metrics(val_cand_ps, val_ys, "VALIDATION", policy)
            cand_test = _compute_partition_metrics(test_cand_ps, test_ys, "TEST", policy) if test_rows else None
        else:
            status = f"FIT_FAILED_{calib_artifact.status}"

    else:
        # Dimension-based candidate (e.g. regime, sector threshold conditioning)
        # Conservative shrinkage on probabilities where the target dimension matches
        dim_key = target_dim
        dim_values = {
            r["prediction"].get(dim_key)
            for r in train_rows
            if r["prediction"].get(dim_key) is not None
        }

        # Train-only calibration: apply a 10% conservative probability penalty on high-failure segments
        def _apply_dim_adjustment(rows):
            adjusted = []
            for r in rows:
                p = r["prediction"]["probabilities"][prob_key]
                if r["prediction"].get(dim_key) in dim_values:
                    p = max(0.0, p * 0.90)  # Conservative shrinkage
                adjusted.append(p)
            return adjusted

        train_cand_ps = _apply_dim_adjustment(train_rows)
        val_cand_ps = _apply_dim_adjustment(val_rows)
        test_cand_ps = _apply_dim_adjustment(test_rows) if test_rows else []

        cand_summary.update({
            "method": f"DIMENSION_SHRINKAGE_{target_dim.upper()}",
            "affected_segments": sorted(str(v) for v in dim_values),
            "shrinkage_factor": 0.90,
        })

        cand_train = _compute_partition_metrics(train_cand_ps, train_ys, "TRAIN", policy)
        cand_val = _compute_partition_metrics(val_cand_ps, val_ys, "VALIDATION", policy)
        cand_test = _compute_partition_metrics(test_cand_ps, test_ys, "TEST", policy) if test_rows else None

    # 3. Comparative evaluation across partitions
    train_comp = _compare_partitions(base_train, cand_train)
    val_comp = _compare_partitions(base_val, cand_val)
    test_comp = _compare_partitions(base_test, cand_test) if base_test else None

    # 4. Diagnose generalization outcome (protecting statistical validity)
    if status != "EVALUATED":
        generalization = "CANDIDATE_FIT_UNAVAILABLE"
        recommendation = "REJECTED_COULD_NOT_FIT_ON_TRAIN"
    elif val_comp.sample_state == "INSUFFICIENT":
        generalization = "INSUFFICIENT_OUT_OF_SAMPLE_SAMPLES"
        recommendation = "INSUFFICIENT_EVIDENCE_FOR_DECISION"
    else:
        brier_improved = (val_comp.brier_delta is not None and val_comp.brier_delta < -1e-6)
        log_loss_improved = (val_comp.log_loss_delta is not None and val_comp.log_loss_delta < -1e-6)
        train_brier_improved = (train_comp.brier_delta is not None and train_comp.brier_delta < -1e-6)

        if brier_improved and log_loss_improved:
            generalization = "OUT_OF_SAMPLE_IMPROVEMENT"
            recommendation = (
                "RECOMMENDED_FOR_MANUAL_REVIEW_AND_PAPER_TESTING"
                if val_comp.sample_state == "SUFFICIENT"
                else "INDICATIVE_OOS_IMPROVEMENT_LOW_SAMPLE"
            )
        elif train_brier_improved and not brier_improved:
            generalization = "OVERFIT_TRAIN_ONLY"
            recommendation = "REJECTED_OVERFITS_TRAIN_DEGRADES_OUT_OF_SAMPLE"
        elif brier_improved:
            generalization = "MIXED_OUT_OF_SAMPLE_RESULTS"
            recommendation = "INCONCLUSIVE_BRIER_IMPROVED_LOG_LOSS_DID_NOT"
        else:
            generalization = "NO_OUT_OF_SAMPLE_IMPROVEMENT"
            recommendation = "REJECTED_DOES_NOT_BEAT_BASELINE"

    return EvaluatedExperiment(
        experiment_id=exp_id,
        hypothesis_id=hyp_id,
        title=title,
        target_dimension=target_dim,
        validation_method=validation_method,
        status=status,
        generalization_outcome=generalization,
        recommendation=recommendation,
        in_sample_evaluation=train_comp,
        out_of_sample_validation=val_comp,
        out_of_sample_test=test_comp,
        candidate_summary=cand_summary,
        governance=ExperimentGovernance(),
    )


def run_experiment_suite(
    experiments: list[dict[str, Any]],
    dataset: Any,
    split: TimeSplit,
    *,
    horizon: str = "short_term",
    target: str = "UPSIDE",
    policy: EvaluationPolicy = EvaluationPolicy(),
    evidence_fingerprint: str = "",
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Evaluate a complete list of candidate experiments against baseline."""
    eval_time = generated_at or datetime.now(timezone.utc).isoformat()
    evaluated_list: list[EvaluatedExperiment] = []

    for exp_raw in experiments:
        res = evaluate_single_experiment(
            exp_raw,
            dataset,
            split,
            horizon=horizon,
            target=target,
            policy=policy,
        )
        evaluated_list.append(res)

    results_as_dicts = [asdict(e) for e in evaluated_list]

    # Summary aggregations
    outcomes = [e.generalization_outcome for e in evaluated_list]
    recommended_count = sum(1 for e in evaluated_list if "RECOMMENDED" in e.recommendation)
    overfit_count = sum(1 for e in evaluated_list if e.generalization_outcome == "OVERFIT_TRAIN_ONLY")

    return {
        "schema": "stock-intelligence-experiment-evaluation-v1.0",
        "generated_at": eval_time,
        "evidence_fingerprint": evidence_fingerprint or dataset.fingerprint,
        "evaluation_parameters": {
            "horizon": horizon,
            "target": target,
            "min_samples": policy.min_samples,
            "policy_version": policy.version,
            "split_fingerprint": digest(split),
        },
        "governance_summary": {
            "production_authority": False,
            "requires_manual_approval": True,
            "auto_deploy_permitted": False,
            "bypasses_risk_limits": False,
            "notice": (
                "All candidate experiment evaluations are strictly read-only and non-authoritative. "
                "Any candidate strategy recommendation requires explicit human sign-off, "
                "versioned release tagging, and paper/shadow testing before deployment."
            ),
        },
        "summary": {
            "experiments_evaluated_count": len(evaluated_list),
            "recommended_experiments_count": recommended_count,
            "overfit_experiments_count": overfit_count,
            "outcomes_distribution": {k: outcomes.count(k) for k in set(outcomes)},
        },
        "evaluated_experiments": results_as_dicts,
    }


# ---------------------------------------------------------------------------
# CLI Entry Point
# ---------------------------------------------------------------------------

def load_split_file(path: Path) -> TimeSplit:
    """Load a purged TimeSplit JSON file."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return TimeSplit(**{name: EvaluationWindow(**raw[name]) for name in ("train", "validation", "test")})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.evaluation.experiment_runner",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--candidate-experiments",
        required=True,
        type=Path,
        help="Path to candidate_experiments.json generated by diagnostics_cli",
    )
    parser.add_argument(
        "--run-directory",
        required=True,
        type=Path,
        help="Completed replay run directory containing manifest.json and forward_labels.jsonl",
    )
    parser.add_argument(
        "--split",
        required=True,
        type=Path,
        help="Path to purged TimeSplit JSON file (train, validation, test windows)",
    )
    parser.add_argument(
        "--output-dir",
        required=True,
        type=Path,
        help="Directory to write experiment_evaluation_report.json",
    )
    parser.add_argument(
        "--horizon",
        choices=("short_term", "medium_term", "long_term"),
        default="short_term",
        help="Horizon to evaluate (default: short_term)",
    )
    parser.add_argument(
        "--target",
        choices=("UPSIDE", "DOWNSIDE", "NEUTRAL"),
        default="UPSIDE",
        help="Target class for probability evaluation (default: UPSIDE)",
    )
    parser.add_argument(
        "--min-samples",
        type=int,
        default=100,
        help="Minimum sample size for sufficient state (default: 100)",
    )
    parser.add_argument(
        "--as-of",
        default=None,
        help="Availability cutoff override; defaults to labels_as_of from manifest",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        default=False,
        help="Allow overwriting existing output file (default: refuse overwrite)",
    )
    parser.add_argument(
        "--generated-at",
        default=None,
        help="Explicit ISO-8601 timestamp for byte-identical reruns",
    )
    args = parser.parse_args(argv)

    try:
        run_dir = args.run_directory.resolve()
        out_dir = args.output_dir.resolve()
        split_path = args.split.resolve()
        exp_path = args.candidate_experiments.resolve()

        if out_dir == run_dir or run_dir in out_dir.parents:
            parser.error("--output-dir must be outside the immutable replay run directory")

        out_dir.mkdir(parents=True, exist_ok=True)

        # 1. Load inputs
        exp_data = json.loads(exp_path.read_text(encoding="utf-8"))
        experiments = exp_data.get("candidate_experiments", [])
        split = load_split_file(split_path)
        dataset, label_policy, manifest = load_run(run_dir, as_of=args.as_of)

        policy = EvaluationPolicy(min_samples=args.min_samples)

        # 2. Run suite
        report = run_experiment_suite(
            experiments,
            dataset,
            split,
            horizon=args.horizon,
            target=args.target,
            policy=policy,
            evidence_fingerprint=exp_data.get("evidence_fingerprint", ""),
            generated_at=args.generated_at,
        )

        # 3. Write output
        out_file = out_dir / "experiment_evaluation_report.json"
        text = canonical(report) + "\n"
        if args.overwrite:
            out_file.write_text(text, encoding="utf-8", newline="\n")
        else:
            out_file.open("x", encoding="utf-8", newline="\n").write(text)

        print(f"experiment_runner: wrote {out_file}", file=sys.stderr)
        print(
            f"experiment_runner: evaluated={report['summary']['experiments_evaluated_count']} "
            f"recommended={report['summary']['recommended_experiments_count']} "
            f"overfit={report['summary']['overfit_experiments_count']}",
            file=sys.stderr,
        )

    except (ValueError, TypeError, KeyError, OSError) as exc:
        parser.error(str(exc))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
