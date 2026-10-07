"""Binary one-vs-rest reliability; reuse the existing multiclass evaluator elsewhere."""
from math import fsum, isfinite, log, sqrt
from bisect import bisect_right
from functools import lru_cache
from statistics import mean, pvariance

from app.backtesting.metrics import ratio
from .policy import EvaluationPolicy


@lru_cache(maxsize=32)
def _bin_edges(count):
    return tuple(i / count for i in range(count + 1))


def probability_bin(probability, count):
    """Route against published edges; int(.58 * 100) incorrectly yields 57."""
    return min(count - 1, bisect_right(_bin_edges(count), probability) - 1)


def confusion(probabilities, outcomes, threshold):
    tp = sum(p >= threshold and y == 1 for p, y in zip(probabilities, outcomes))
    fp = sum(p >= threshold and y == 0 for p, y in zip(probabilities, outcomes))
    tn = sum(p < threshold and y == 0 for p, y in zip(probabilities, outcomes))
    fn = sum(p < threshold and y == 1 for p, y in zip(probabilities, outcomes))
    return {"threshold": threshold, "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "accuracy": ratio(tp + tn, len(outcomes)), "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, tp + fn), "specificity": ratio(tn, tn + fp),
        "false_positive_rate": ratio(fp, fp + tn)}


def binary_metrics(probabilities, outcomes, *, policy=EvaluationPolicy(), baseline_probability=None):
    """Equal observation weights only. Baseline must be frozen from TRAIN by caller.

    Probability endpoints are valid; clipping affects log loss only. All bins
    stay visible. Null ratios mean undefined denominators, never silent zeros.
    """
    ps, ys = tuple(probabilities), tuple(outcomes)
    if len(ps) != len(ys):
        raise ValueError("Probability/outcome lengths differ")
    if (any(isinstance(p, bool) or not isinstance(p, (int, float)) or not isfinite(p) or not 0 <= p <= 1 for p in ps)
            or any(type(y) not in (int, bool) or y not in (0, 1) for y in ys)):
        raise ValueError("Finite probabilities and binary outcomes required")
    if baseline_probability is not None and (isinstance(baseline_probability, bool)
            or not isfinite(baseline_probability) or not 0 <= baseline_probability <= 1):
        raise ValueError("Invalid training baseline")
    n = len(ps)
    bins = [[] for _ in range(policy.bins)]
    for p, y in zip(ps, ys):
        bins[probability_bin(p, policy.bins)].append((p, y))
    buckets = []
    for index, values in enumerate(bins):
        size = len(values)
        predicted = mean(p for p, _ in values) if size else None
        observed = mean(y for _, y in values) if size else None
        buckets.append({"lower": index / policy.bins, "upper": (index + 1) / policy.bins,
            "upper_inclusive": index == policy.bins - 1, "count": size,
            "state": "SUFFICIENT" if size >= policy.bucket_min_samples else "INSUFFICIENT",
            "mean_probability": predicted, "observed_frequency": observed,
            "calibration_gap_observed_minus_predicted": observed - predicted if size else None,
            "confidence_interval": None,
            "confidence_interval_status": "UNAVAILABLE_DEPENDENT_OVERLAPPING_OBSERVATIONS"})
    brier = mean((p - y) ** 2 for p, y in zip(ps, ys)) if n else None
    baseline_brier = mean((baseline_probability - y) ** 2 for y in ys) if n and baseline_probability is not None else None
    clipped = [max(policy.log_loss_floor, min(1 - policy.log_loss_floor, p)) for p in ps]
    gaps = [abs(b["calibration_gap_observed_minus_predicted"]) for b in buckets if b["count"]]
    return {"sample_count": n, "sample_state": policy.sample_state(n), "weighting": "UNWEIGHTED",
        "positive_outcome_rate": mean(ys) if n else None,
        "mean_predicted_probability": mean(ps) if n else None, "observed_outcome_frequency": mean(ys) if n else None,
        "brier_score": brier, "brier_skill_score": 1 - brier / baseline_brier if baseline_brier else None,
        "baseline_probability": baseline_probability, "baseline_brier_score": baseline_brier,
        "brier_skill_status": "AVAILABLE_TRAIN_BASE_RATE" if baseline_brier else "UNAVAILABLE_NO_NONZERO_TRAIN_BASELINE",
        "log_loss": -mean(y * log(p) + (1 - y) * log(1 - p) for p, y in zip(clipped, ys)) if n else None,
        "ece": fsum(b["count"] * abs(b["calibration_gap_observed_minus_predicted"]) for b in buckets if b["count"]) / n if n else None,
        "mce": max(gaps) if gaps else None, "calibration_buckets": buckets,
        "sharpness_probability_stddev": sqrt(pvariance(ps)) if n else None,
        "mean_probability_entropy_nats": mean(-fsum(v * log(v) for v in (p, 1 - p) if v) for p in ps) if n else None,
        "calibration_slope": None, "calibration_intercept": None,
        "slope_intercept_status": "UNAVAILABLE_NO_INDEPENDENCE_OR_CLUSTER_INFERENCE_POLICY",
        "threshold_metrics": [confusion(ps, ys, threshold) for threshold in policy.thresholds],
        "reliability_claim": "DESCRIPTIVE_ONLY_NOT_A_CALIBRATION_CERTIFICATION"}
