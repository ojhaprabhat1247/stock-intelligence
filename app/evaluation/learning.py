"""AI Learning & Evaluation System V1: Failure Diagnostics, Pattern Analysis,
Epistemic Boundary (Facts vs Hypotheses), and Safe Experimentation Contracts.

Guarantees:
- Read-only analysis over immutable ReplaySnapshot and ForwardOutcome joins.
- Strict separation between empirical verified facts and generated hypotheses.
- Candidate improvements cannot auto-deploy, modify production strategies,
  or bypass risk limits.
- Experiment specifications are content-addressed and time-ordered out-of-sample.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from hashlib import sha256
import json
from math import isfinite
from typing import Any

from app.backtesting.models import canonical, digest, utc
from app.backtesting.metrics import ratio
from .policy import EvaluationPolicy
from .metrics import binary_metrics


@dataclass(frozen=True)
class FailedPrediction:
    snapshot_id: str
    symbol: str
    evaluation_time: str
    horizon: str
    predicted_upside_probability: float
    confidence: float
    coverage: float
    realized_class: str
    forward_return: float
    excess_return: float | None
    mfe: float | None
    mae: float | None
    max_drawdown: float | None
    regime: str | None
    sector: str | None
    failure_type: str


@dataclass(frozen=True)
class MissedWinner:
    snapshot_id: str
    symbol: str
    evaluation_time: str
    horizon: str
    predicted_upside_probability: float
    confidence: float
    coverage: float
    realized_class: str
    forward_return: float
    excess_return: float | None
    mfe: float | None
    regime: str | None
    sector: str | None
    miss_reason: str


@dataclass(frozen=True)
class EarlyExitDiagnostic:
    snapshot_id: str
    symbol: str
    evaluation_time: str
    horizon: str
    forward_return: float
    mfe: float
    mae: float
    max_drawdown: float
    time_to_threshold: int | None
    path_vulnerability: str


@dataclass(frozen=True)
class CalibrationGap:
    target: str
    bucket_lower: float
    bucket_upper: float
    count: int
    mean_predicted: float | None
    observed_frequency: float | None
    gap: float | None
    diagnosis: str


@dataclass(frozen=True)
class FailurePattern:
    pattern_id: str
    dimension: str
    dimension_value: str
    failure_count: int
    total_samples: int
    failure_rate: float
    baseline_failure_rate: float
    relative_risk: float
    sample_state: str


@dataclass(frozen=True)
class VerifiedFact:
    fact_id: str
    fact_type: str
    title: str
    metrics: dict[str, Any]
    sample_count: int
    temporal_range: tuple[str, str]
    evidence_fingerprint: str
    immutable: bool = True
    verified: bool = True

    def __post_init__(self):
        if not self.verified:
            raise ValueError("VerifiedFact must be empirically verified")


@dataclass(frozen=True)
class EvaluationHypothesis:
    hypothesis_id: str
    grounded_fact_ids: tuple[str, ...]
    target_dimension: str
    statement: str
    rationale: str
    suggested_action: str
    confidence: float
    status: str = "HYPOTHESIS_ONLY"
    verified: bool = False

    def __post_init__(self):
        if self.verified:
            raise ValueError("EvaluationHypothesis cannot claim verified status prior to validation")
        if self.status != "HYPOTHESIS_ONLY":
            raise ValueError("EvaluationHypothesis initial status must be HYPOTHESIS_ONLY")


@dataclass(frozen=True)
class ExperimentGovernance:
    production_authority: bool = False
    requires_manual_approval: bool = True
    auto_deploy_permitted: bool = False
    bypasses_risk_limits: bool = False
    rollback_plan: str = "Revert to baseline configuration hash and retain existing weights"
    approval_status: str = "PENDING_MANUAL_REVIEW"
    approved_by: str | None = None
    approval_timestamp: str | None = None

    def __post_init__(self):
        if self.production_authority:
            raise ValueError("Experiments must never have production authority")
        if not self.requires_manual_approval:
            raise ValueError("Experiments must require manual approval")
        if self.auto_deploy_permitted:
            raise ValueError("Auto-deploy is strictly forbidden for candidate experiments")
        if self.bypasses_risk_limits:
            raise ValueError("Experiments must never bypass risk limits")


@dataclass(frozen=True)
class EvaluationExperiment:
    experiment_id: str
    hypothesis_id: str
    title: str
    baseline_policy_fingerprint: str
    candidate_modifications: dict[str, Any]
    validation_method: str
    governance: ExperimentGovernance = field(default_factory=ExperimentGovernance)


def diagnose_prediction_outcomes(
    rows: list[dict[str, Any]],
    policy: EvaluationPolicy = EvaluationPolicy(),
    *,
    bullish_threshold: float = 0.5,
    stop_mae_threshold: float = -0.05,
) -> dict[str, Any]:
    """Track immutable predictions and outcomes, identifying failure modes and gaps.

    - Failed predictions: overconfident upside probability with downside/excess-loss outcome.
    - Missed winners: actual winners with low predicted upside or low confidence.
    - Early exits: favorable excursion (MFE) accompanied by severe prior/intraperiod adverse excursion (MAE).
    - Calibration errors: bucket-level gaps where predicted diverges from observed.
    """
    failed_predictions: list[FailedPrediction] = []
    missed_winners: list[MissedWinner] = []
    early_exits: list[EarlyExitDiagnostic] = []

    for r in rows:
        pred = r["prediction"]
        out = r["outcome"]
        probs = pred["probabilities"]
        upside_p = probs.get("upside_probability", 0.0)
        confidence = pred.get("confidence", 0.0)
        coverage = pred.get("coverage", 0.0)
        regime = pred.get("regime")
        sector = pred.get("sector")
        fwd_ret = out.get("forward_return")
        excess_ret = out.get("excess_return")
        realized_c = r.get("forecast_target_class", out.get("realized_class"))
        mfe = out.get("mfe")
        mae = out.get("mae")
        drawdown = out.get("max_drawdown")
        crossing = out.get("time_to_threshold")
        eval_time = r["evaluation_time"]
        snap_id = r["snapshot_id"]
        symbol = r["symbol"]
        horizon = r["horizon"]

        if fwd_ret is None:
            continue

        # 1. Failed Predictions (False Positives / Directional Inversions)
        if upside_p >= bullish_threshold:
            failure_type = None
            if realized_c == "DOWNSIDE":
                failure_type = "OVERCONFIDENT_BULLISH_DOWNSIDE"
            elif excess_ret is not None and excess_ret < 0:
                failure_type = "EXCESS_RETURN_DEFICIT"
            elif fwd_ret < 0:
                failure_type = "NEGATIVE_RETURN"

            if failure_type:
                failed_predictions.append(
                    FailedPrediction(
                        snapshot_id=snap_id,
                        symbol=symbol,
                        evaluation_time=eval_time,
                        horizon=horizon,
                        predicted_upside_probability=upside_p,
                        confidence=confidence,
                        coverage=coverage,
                        realized_class=realized_c,
                        forward_return=fwd_ret,
                        excess_return=excess_ret,
                        mfe=mfe,
                        mae=mae,
                        max_drawdown=drawdown,
                        regime=regime,
                        sector=sector,
                        failure_type=failure_type,
                    )
                )

        # 2. Missed Winners (False Negatives)
        # Winner definition: realized class is UPSIDE and excess return >= 0 (if benchmark available)
        is_winner = realized_c == "UPSIDE" and (excess_ret is None or excess_ret >= 0)
        if is_winner and upside_p < bullish_threshold:
            miss_reason = "PREDICTED_DOWNSIDE" if realized_c == "UPSIDE" and probs.get("downside_probability", 0.0) > upside_p else (
                "PREDICTED_NEUTRAL" if probs.get("neutral_probability", 0.0) >= upside_p else "LOW_CONFIDENCE_OMISSION"
            )
            missed_winners.append(
                MissedWinner(
                    snapshot_id=snap_id,
                    symbol=symbol,
                    evaluation_time=eval_time,
                    horizon=horizon,
                    predicted_upside_probability=upside_p,
                    confidence=confidence,
                    coverage=coverage,
                    realized_class=realized_c,
                    forward_return=fwd_ret,
                    excess_return=excess_ret,
                    mfe=mfe,
                    regime=regime,
                    sector=sector,
                    miss_reason=miss_reason,
                )
            )

        # 3. Early Exits / Path Dynamics Analysis
        # If stock had positive excursion but severe adverse excursion (MAE <= stop_mae_threshold),
        # an active strategy would have experienced stop-out or early exit distress before maturity.
        if mfe is not None and mae is not None and mfe > 0:
            vulnerability = None
            if mae <= stop_mae_threshold:
                if mfe >= abs(mae):
                    vulnerability = "ADVERSE_EXCURSION_BEFORE_RECOVERY"
                else:
                    vulnerability = "SEVERE_DRAWDOWN_DOMINANCE"
            elif drawdown is not None and drawdown <= stop_mae_threshold:
                vulnerability = "INTRAPERIOD_DRAWDOWN_SHOCK"

            if vulnerability:
                early_exits.append(
                    EarlyExitDiagnostic(
                        snapshot_id=snap_id,
                        symbol=symbol,
                        evaluation_time=eval_time,
                        horizon=horizon,
                        forward_return=fwd_ret,
                        mfe=mfe,
                        mae=mae,
                        max_drawdown=drawdown or 0.0,
                        time_to_threshold=crossing,
                        path_vulnerability=vulnerability,
                    )
                )

    # 4. Calibration Gaps
    calibration_gaps: list[CalibrationGap] = []
    if rows:
        ps = [r["prediction"]["probabilities"]["upside_probability"] for r in rows]
        ys = [int(r.get("forecast_target_class", r["outcome"].get("realized_class")) == "UPSIDE") for r in rows]
        b_metrics = binary_metrics(ps, ys, policy=policy)
        for b in b_metrics["calibration_buckets"]:
            gap = b["calibration_gap_observed_minus_predicted"]
            if gap is not None and b["count"] > 0:
                if gap < -0.05:
                    diag = "OVERCONFIDENT" if b["state"] != "INSUFFICIENT" else "INDICATION_OVERCONFIDENT_SMALL_SAMPLE"
                elif gap > 0.05:
                    diag = "UNDERCONFIDENT" if b["state"] != "INSUFFICIENT" else "INDICATION_UNDERCONFIDENT_SMALL_SAMPLE"
                else:
                    diag = "WELL_CALIBRATED"
            elif b["state"] == "INSUFFICIENT":
                diag = "INSUFFICIENT_SAMPLE"
            else:
                diag = "EMPTY_BUCKET"

            calibration_gaps.append(
                CalibrationGap(
                    target="UPSIDE",
                    bucket_lower=b["lower"],
                    bucket_upper=b["upper"],
                    count=b["count"],
                    mean_predicted=b["mean_probability"],
                    observed_frequency=b["observed_frequency"],
                    gap=gap,
                    diagnosis=diag,
                )
            )

    return {
        "failed_predictions": failed_predictions,
        "missed_winners": missed_winners,
        "early_exits": early_exits,
        "calibration_gaps": calibration_gaps,
        "sample_count": len(rows),
        "failed_prediction_count": len(failed_predictions),
        "missed_winner_count": len(missed_winners),
        "early_exit_count": len(early_exits),
    }


def mine_failure_patterns(
    failed_predictions: list[FailedPrediction],
    all_rows: list[dict[str, Any]],
    policy: EvaluationPolicy = EvaluationPolicy(),
) -> list[FailurePattern]:
    """Mine recurring failure patterns across dimensions (regime, sector, horizon)."""
    if not all_rows:
        return []

    total_predictions = len(all_rows)
    total_failures = len(failed_predictions)
    baseline_failure_rate = total_failures / total_predictions if total_predictions else 0.0

    patterns: list[FailurePattern] = []

    for dim in ("regime", "sector", "horizon"):
        # Count totals in each segment
        seg_totals: Counter[str] = Counter()
        for r in all_rows:
            val = r["prediction"].get(dim) if dim != "horizon" else r.get("horizon")
            if val:
                seg_totals[val] += 1

        # Count failures in each segment
        seg_failures: Counter[str] = Counter()
        for f in failed_predictions:
            val = getattr(f, dim)
            if val:
                seg_failures[val] += 1

        for val, count in seg_failures.items():
            tot = seg_totals.get(val, 0)
            if tot == 0:
                continue
            f_rate = count / tot
            rel_risk = f_rate / baseline_failure_rate if baseline_failure_rate > 0 else 1.0
            pattern_key = f"{dim}:{val}:{count}/{tot}"
            pid = sha256(pattern_key.encode("utf-8")).hexdigest()
            patterns.append(
                FailurePattern(
                    pattern_id=pid,
                    dimension=dim,
                    dimension_value=val,
                    failure_count=count,
                    total_samples=tot,
                    failure_rate=f_rate,
                    baseline_failure_rate=baseline_failure_rate,
                    relative_risk=rel_risk,
                    sample_state=policy.sample_state(tot),
                )
            )

    patterns.sort(key=lambda p: (-p.relative_risk, -p.failure_count))
    return patterns


def synthesize_epistemic_boundary(
    diagnostics: dict[str, Any],
    patterns: list[FailurePattern],
    evidence_fingerprint: str,
    temporal_range: tuple[str, str],
) -> tuple[list[VerifiedFact], list[EvaluationHypothesis]]:
    """Synthesize empirical evidence into immutable VerifiedFacts and falsifiable Hypotheses.

    Guarantees:
    - VerifiedFacts represent mathematically observed data only.
    - EvaluationHypotheses represent candidate explanations and improvement paths,
      explicitly unverified and non-authoritative.
    """
    facts: list[VerifiedFact] = []
    hypotheses: list[EvaluationHypothesis] = []

    sample_count = diagnostics["sample_count"]
    fail_count = diagnostics["failed_prediction_count"]
    miss_count = diagnostics["missed_winner_count"]
    early_count = diagnostics["early_exit_count"]

    # Fact 1: Empirical Failure & Miss Rates
    base_metrics = {
        "failure_count": fail_count,
        "missed_winner_count": miss_count,
        "early_exit_count": early_count,
        "failure_rate": fail_count / sample_count if sample_count else 0.0,
        "missed_rate": miss_count / sample_count if sample_count else 0.0,
    }
    fact_1_key = f"FACT_EMPIRICAL_RATES:{evidence_fingerprint}:{sample_count}"
    fact_1_id = sha256(fact_1_key.encode("utf-8")).hexdigest()
    facts.append(
        VerifiedFact(
            fact_id=fact_1_id,
            fact_type="EMPIRICAL_OUTCOME_RATES",
            title="Measured empirical prediction failure, miss, and early exit rates",
            metrics=base_metrics,
            sample_count=sample_count,
            temporal_range=temporal_range,
            evidence_fingerprint=evidence_fingerprint,
        )
    )

    # Fact 2: Calibration Overconfidence Gaps
    overconfident_gaps = [g for g in diagnostics["calibration_gaps"] if "OVERCONFIDENT" in g.diagnosis]
    if overconfident_gaps:
        calib_metrics = {
            "overconfident_bucket_count": len(overconfident_gaps),
            "buckets": [
                {
                    "range": [g.bucket_lower, g.bucket_upper],
                    "predicted": g.mean_predicted,
                    "observed": g.observed_frequency,
                    "gap": g.gap,
                    "diagnosis": g.diagnosis,
                }
                for g in overconfident_gaps
            ],
        }
        fact_2_key = f"FACT_CALIB_OVERCONFIDENCE:{evidence_fingerprint}:{len(overconfident_gaps)}"
        fact_2_id = sha256(fact_2_key.encode("utf-8")).hexdigest()
        facts.append(
            VerifiedFact(
                fact_id=fact_2_id,
                fact_type="CALIBRATION_OVERCONFIDENCE_GAPS",
                title="Systematic overconfidence observed in upper prediction bins",
                metrics=calib_metrics,
                sample_count=sum(g.count for g in overconfident_gaps),
                temporal_range=temporal_range,
                evidence_fingerprint=evidence_fingerprint,
            )
        )

        # Hypothesis corresponding to calibration overconfidence
        hyp_1_key = f"HYP_CALIBRATION_SHRINKAGE:{fact_2_id}"
        hyp_1_id = sha256(hyp_1_key.encode("utf-8")).hexdigest()
        hypotheses.append(
            EvaluationHypothesis(
                hypothesis_id=hyp_1_id,
                grounded_fact_ids=(fact_2_id,),
                target_dimension="calibration",
                statement="Platt or isotonic probability scaling on train fold will reduce Brier error and log loss.",
                rationale="Observed frequencies in high-confidence bins fall significantly short of predicted probabilities.",
                suggested_action="Fit train-only Platt calibration candidate and evaluate on out-of-sample validation fold.",
                confidence=0.75,
            )
        )

    # Fact 3 & Hypotheses for Disproportionate Failure Patterns
    high_risk_patterns = [p for p in patterns if p.relative_risk >= 1.25]
    for p in high_risk_patterns[:3]:
        p_metrics = {
            "dimension": p.dimension,
            "dimension_value": p.dimension_value,
            "failure_rate": p.failure_rate,
            "baseline_failure_rate": p.baseline_failure_rate,
            "relative_risk": p.relative_risk,
            "sample_state": p.sample_state,
        }
        p_fact_key = f"FACT_PATTERN:{evidence_fingerprint}:{p.pattern_id}"
        p_fact_id = sha256(p_fact_key.encode("utf-8")).hexdigest()
        facts.append(
            VerifiedFact(
                fact_id=p_fact_id,
                fact_type="FAILURE_PATTERN_CONCENTRATION",
                title=f"Elevated failure concentration in {p.dimension}={p.dimension_value}",
                metrics=p_metrics,
                sample_count=p.total_samples,
                temporal_range=temporal_range,
                evidence_fingerprint=evidence_fingerprint,
            )
        )

        hyp_p_key = f"HYP_DIMENSION_FILTER:{p_fact_id}"
        hyp_p_id = sha256(hyp_p_key.encode("utf-8")).hexdigest()
        hypotheses.append(
            EvaluationHypothesis(
                hypothesis_id=hyp_p_id,
                grounded_fact_ids=(p_fact_id,),
                target_dimension=p.dimension,
                statement=f"Conditioning prediction confidence or raising threshold for {p.dimension}={p.dimension_value} will reduce false positives.",
                rationale=f"Observed relative risk is {p.relative_risk:.2f}x baseline.",
                suggested_action=f"Test candidate threshold adjustment or confidence penalty for {p.dimension_value}.",
                confidence=0.70 if p.sample_state != "INSUFFICIENT" else 0.50,
            )
        )

    return facts, hypotheses


def design_reproducible_experiment(
    hypothesis: EvaluationHypothesis,
    baseline_policy_fingerprint: str,
    candidate_modifications: dict[str, Any],
    *,
    validation_method: str = "TIME_ORDERED_OUT_OF_SAMPLE",
) -> EvaluationExperiment:
    """Design a reproducible, content-addressed experiment with strict governance gates."""
    raw_spec = {
        "hypothesis_id": hypothesis.hypothesis_id,
        "baseline_policy_fingerprint": baseline_policy_fingerprint,
        "candidate_modifications": candidate_modifications,
        "validation_method": validation_method,
    }
    exp_id = digest(raw_spec)
    title = f"Experiment for {hypothesis.target_dimension}: {hypothesis.statement[:60]}..."
    return EvaluationExperiment(
        experiment_id=exp_id,
        hypothesis_id=hypothesis.hypothesis_id,
        title=title,
        baseline_policy_fingerprint=baseline_policy_fingerprint,
        candidate_modifications=candidate_modifications,
        validation_method=validation_method,
        governance=ExperimentGovernance(),
    )


def run_learning_analysis(
    rows: list[dict[str, Any]],
    policy: EvaluationPolicy = EvaluationPolicy(),
    *,
    evidence_fingerprint: str = "",
) -> dict[str, Any]:
    """Execute complete end-to-end learning analysis over evaluation dataset rows."""
    if not rows:
        return {
            "status": "NO_DATA",
            "diagnostics": {},
            "patterns": [],
            "verified_facts": [],
            "hypotheses": [],
            "candidate_experiments": [],
        }

    times = [r["evaluation_time"] for r in rows if "evaluation_time" in r]
    temporal_range = (min(times), max(times)) if times else ("UNKNOWN", "UNKNOWN")
    fp = evidence_fingerprint or digest(rows)

    diagnostics = diagnose_prediction_outcomes(rows, policy=policy)
    patterns = mine_failure_patterns(diagnostics["failed_predictions"], rows, policy=policy)
    facts, hypotheses = synthesize_epistemic_boundary(diagnostics, patterns, fp, temporal_range)

    experiments = [
        design_reproducible_experiment(h, policy.version, {"target_dimension": h.target_dimension, "suggested_action": h.suggested_action})
        for h in hypotheses
    ]

    return {
        "status": "ANALYZED",
        "evidence_fingerprint": fp,
        "temporal_range": temporal_range,
        "sample_count": len(rows),
        "failed_prediction_count": len(diagnostics["failed_predictions"]),
        "missed_winner_count": len(diagnostics["missed_winners"]),
        "early_exit_count": len(diagnostics["early_exits"]),
        "diagnostics": {
            "failed_sample": [asdict(f) for f in diagnostics["failed_predictions"][:10]],
            "missed_sample": [asdict(m) for m in diagnostics["missed_winners"][:10]],
            "early_exit_sample": [asdict(e) for e in diagnostics["early_exits"][:10]],
            "calibration_gaps": [asdict(g) for g in diagnostics["calibration_gaps"]],
        },
        "patterns": [asdict(p) for p in patterns],
        "verified_facts": [asdict(f) for f in facts],
        "hypotheses": [asdict(h) for h in hypotheses],
        "candidate_experiments": [asdict(e) for e in experiments],
    }
