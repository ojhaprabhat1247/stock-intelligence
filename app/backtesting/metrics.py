"""Descriptive evaluation, never calibration or automatic policy fitting."""
from collections import Counter, defaultdict
from math import fsum, log, isfinite
from statistics import mean
from .models import BacktestMetrics, canonical, utc
from .policy import CLASSES, LABEL_POLICY

PROBABILITY_KEYS = ("upside_probability", "neutral_probability", "downside_probability")


def ratio(a, b):
    return a / b if b else None


def _probabilities(row):
    raw = row["prediction"].get("probabilities")
    if not raw or row["outcome"]["status"] != "AVAILABLE":
        return None
    values = [raw.get(k) for k in PROBABILITY_KEYS]
    if (any(isinstance(p, bool) or not isinstance(p, (int, float)) or not isfinite(p) or not 0 <= p <= 1 for p in values)
            or abs(fsum(values) - 1) > 1e-10 or row["outcome"]["realized_class"] not in CLASSES):
        raise ValueError("Invalid evaluated probability distribution/class")
    return values


def forecast_metrics(rows, policy=LABEL_POLICY):
    confusion = {c: {d: 0 for d in CLASSES} for c in CLASSES}
    bins = [[[] for _ in range(policy.calibration_bins)] for _ in CLASSES]
    top_bins = [[] for _ in range(policy.calibration_bins)]
    brier, losses, correct, entropy, sharpness, signed = [], [], [], [], [], []
    for row in rows:
        probabilities = _probabilities(row)
        if probabilities is None:
            continue
        actual = CLASSES.index(row["outcome"]["realized_class"])
        predicted = max(range(3), key=lambda i: probabilities[i])
        confusion[CLASSES[actual]][CLASSES[predicted]] += 1
        brier.append(fsum((p - (i == actual)) ** 2 for i, p in enumerate(probabilities)))
        losses.append(-log(max(policy.log_loss_floor, probabilities[actual])))
        correct.append(predicted == actual)
        if actual != 1:
            direction = 0 if probabilities[0] > probabilities[2] else 2 if probabilities[2] > probabilities[0] else 1
            signed.append(direction == actual)
        sharpness.append(max(probabilities))
        entropy.append(-fsum(p * log(p) for p in probabilities if p))
        for i, p in enumerate(probabilities):
            bins[i][min(policy.calibration_bins - 1, int(p * policy.calibration_bins))].append((p, int(i == actual)))
        top_bins[min(policy.calibration_bins - 1, int(max(probabilities) * policy.calibration_bins))].append((max(probabilities), int(actual == predicted)))
    def bucket_output(buckets):
        return [{"lower": i / policy.calibration_bins, "upper": (i + 1) / policy.calibration_bins,
            "count": len(values), "mean_probability": mean(p for p, _ in values) if values else None,
            "observed_frequency": mean(y for _, y in values) if values else None} for i, values in enumerate(buckets)]
    def ece(buckets):
        return fsum(len(b) * abs(mean(p for p, _ in b) - mean(y for _, y in b)) for b in buckets if b) / len(brier) if brier else None
    return {"sample_count": len(brier), "missing_prediction_or_label_count": len(rows) - len(brier),
        "directional_accuracy": mean(signed) if signed else None, "directional_sample_count": len(signed),
        "three_class_accuracy": mean(correct) if correct else None, "confusion_matrix_actual_by_predicted": confusion,
        "brier_score_sum_over_classes": mean(brier) if brier else None,
        "multiclass_log_loss": mean(losses) if losses else None,
        "calibration_buckets": {c: bucket_output(bins[i]) for i, c in enumerate(CLASSES)},
        "classwise_ece": {c: ece(bins[i]) for i, c in enumerate(CLASSES)},
        "top_label_calibration_buckets": bucket_output(top_bins), "ece_top_label": ece(top_bins),
        "sharpness_mean_max_probability": mean(sharpness) if sharpness else None,
        "mean_entropy_nats": mean(entropy) if entropy else None,
        "calibration_status": "HEURISTIC_PRIOR_EVALUATED_NOT_CALIBRATED"}


def discovery_metrics(rows, policy=LABEL_POLICY):
    eligible = [r for r in rows if r["outcome"]["status"] == "AVAILABLE" and r["outcome"]["hit"] is not None]
    winners = [r for r in eligible if r["outcome"]["hit"]]
    candidates = [r for r in eligible if r["prediction"]["retained"]]
    found = [r for r in winners if r["prediction"]["retained"]]
    sufficient = [r for r in found if r["prediction"]["rank"] <= max(policy.top_k)]
    negatives = [r for r in eligible if r["outcome"]["realized_class"] == "DOWNSIDE"]
    false = [r for r in negatives if r["prediction"]["retained"] or
        (r["prediction"]["probabilities"] or {}).get("upside_probability", 0.) >= policy.strong_upside_probability]
    topk = {}
    for k in policy.top_k:
        captured = sum(r["prediction"]["rank"] <= k for r in winners)
        topk[str(k)] = {"winner_recall": ratio(captured, len(winners)), "winners_captured": captured,
            "labelled_winners": len(winners), "ranking_population": "ALL_SUCCESSFUL_REPLAYS_BEFORE_LABEL_FILTERING"}
    # Detection is measured on the supplied schedule, never inferred between scans.
    by_symbol = defaultdict(list)
    for r in rows:
        by_symbol[r["outcome"]["symbol"]].append(r)
    detections = []
    for symbol, observations in sorted(by_symbol.items()):
        observations.sort(key=lambda r: r["outcome"]["evaluation_time"])
        winner_rows = [r for r in observations if r["outcome"].get("hit") is True]
        if not winner_rows:
            continue
        detected = next((r for r in observations if r["prediction"]["retained"]), None)
        first_scan = utc(observations[0]["outcome"]["evaluation_time"])
        detected_at = utc(detected["outcome"]["evaluation_time"]) if detected else None
        event_times = [utc(r["outcome"]["threshold_at"]) for r in winner_rows if r["outcome"].get("threshold_at")]
        event = min(event_times) if event_times else None
        detections.append({"symbol": symbol, "first_detection_at": detected_at,
            "time_to_detection_days": (detected_at - first_scan).total_seconds() / 86400 if detected_at else None,
            "lead_time_before_threshold_days": (event - detected_at).total_seconds() / 86400 if detected_at and event else None,
            "basis": "FIRST_RETAINED_SCHEDULED_SCAN_TO_FIRST_OBSERVED_CLOSE_THRESHOLD; NOT_BREAKOUT_CAUSALITY"})
    retained_returns = sorted(r["outcome"]["forward_return"] for r in candidates)
    return {"replay_count": len(rows), "labelled_count": len(eligible), "label_coverage": ratio(len(eligible), len(rows)),
        "candidate_count": len(candidates), "winner_count": len(winners),
        "candidate_precision": ratio(len(found), len(candidates)), "winner_recall": ratio(len(found), len(winners)),
        "missed_winner_rate": ratio(len(winners) - len(sufficient), len(winners)),
        "sufficient_discovery_rule": f"RETAINED_AND_RANK_LE_{max(policy.top_k)}",
        "winner_rank_percentiles": [r["prediction"]["rank_percentile"] for r in winners],
        "top_k": topk, "false_positive_count": len(false), "downside_count": len(negatives),
        "false_positive_rate_among_downside": ratio(len(false), len(negatives)),
        "retained_candidate_outcomes": dict(Counter(r["outcome"]["realized_class"] for r in candidates)),
        "retained_returns": {"count": len(retained_returns), "mean": mean(retained_returns) if retained_returns else None,
            "min": min(retained_returns) if retained_returns else None, "max": max(retained_returns) if retained_returns else None},
        "detection": detections}


def aggregate_metrics(records, failures, *, requested_events, snapshot_count, policy=LABEL_POLICY):
    output = {"requested_events": requested_events, "replay_snapshots": snapshot_count,
        "replay_coverage": ratio(snapshot_count, requested_events),
        "failure_counts_by_phase": dict(Counter(f.phase.value for f in failures)),
        "failure_counts_by_reason": dict(Counter(f.phase.value + ":" + f.reason for f in failures)),
        "label_policy": policy, "horizons": {}}
    for horizon in policy.horizons:
        rows = [r.payload() for r in records if r.horizon == horizon.name]
        stratified = {}
        for field in ("coverage", "confidence"):
            stratified[field] = {f"{low}-{low + 25}": forecast_metrics([r for r in rows
                if low <= r["prediction"][field] <= low + 25 and (low == 0 or r["prediction"][field] > low)], policy)
                for low in (0, 25, 50, 75)}
        decisions = {}
        for state in sorted({r["prediction"]["decision_state"] for r in rows}):
            group = [r for r in rows if r["prediction"]["decision_state"] == state]
            labelled = [r for r in group if r["outcome"]["status"] == "AVAILABLE"]
            decisions[state] = {"count": len(group), "labelled_count": len(labelled),
                "mean_forward_return": mean(r["outcome"]["forward_return"] for r in labelled) if labelled else None,
                "realized_classes": dict(Counter(r["outcome"]["realized_class"] for r in labelled)),
                "execution_eligible_count": sum(r["prediction"]["execution_eligible"] for r in group),
                "fills_or_pnl": "NOT_SIMULATED"}
        output["horizons"][horizon.name] = {"forecast": forecast_metrics(rows, policy),
            "stratified": stratified, "discovery": discovery_metrics(rows, policy), "decision_states": decisions,
            "label_statuses": dict(Counter(r["outcome"]["status"] for r in rows)),
            "label_unavailable_reasons": dict(Counter(r["outcome"]["reason"] for r in rows if r["outcome"]["status"] != "AVAILABLE"))}
    return BacktestMetrics(canonical(output))
