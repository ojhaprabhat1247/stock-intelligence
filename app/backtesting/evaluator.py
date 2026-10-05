"""Join frozen predictions to outcomes. Nothing here feeds a production model."""
from dataclasses import asdict
from .models import (EvaluationRecord, MissedWinnerRecord, FalsePositiveRecord,
                     ReplaySnapshot, canonical, utc)
from .policy import LABEL_POLICY


def evaluate_snapshot(snapshot, outcome, *, rank, cohort_size, policy=LABEL_POLICY):
    if not isinstance(snapshot, ReplaySnapshot) or outcome.snapshot_id != snapshot.snapshot_id:
        raise ValueError("Outcome must reference the frozen prediction")
    source = snapshot.payload()
    if outcome.policy_version != policy.version or outcome.symbol != source["symbol"] or utc(outcome.evaluation_time) != utc(source["evaluation_time"]):
        raise ValueError("Evaluation identity/policy mismatch")
    forecast = source["forecast"].get(outcome.horizon, {})
    discovery = source["discovery"]
    probabilities = forecast.get("probability_estimate")
    prediction = {"probabilities": probabilities, "confidence": forecast.get("confidence", 0.),
        "coverage": forecast.get("coverage", 0.), "calibration_status": forecast.get("calibration_status"),
        "decision_state": source["decision_state"], "trade_plan_status": source["trade_plan"].get("status"),
        "execution_eligible": source["decision_state"] == "BUY_READY" and source["trade_plan"].get("status") == "VALID",
        "execution_evaluation": "ELIGIBILITY_ONLY_NO_FILLS_OR_PNL",
        "discovery_score": discovery.get("score"), "discovery_state": discovery.get("state"),
        "retained": discovery.get("retained") is True, "rank": rank, "cohort_size": cohort_size,
        "rank_percentile": (cohort_size - rank + 1) / cohort_size if cohort_size else None}
    body = {"prediction": prediction, "outcome": asdict(outcome)}
    # Reject malformed model output at this event boundary, before aggregation,
    # so another symbol/date can still be evaluated.
    from .metrics import _probabilities
    _probabilities(body)
    record = EvaluationRecord(snapshot.snapshot_id, source["symbol"], utc(source["evaluation_time"]), outcome.horizon, canonical(body))
    # Evidence and outcomes are separate immutable fields, even in error analysis.
    evidence = canonical({k: source[k] for k in ("technical", "sector_classification", "fundamental", "valuation",
        "discovery", "forecast", "decision_state", "trade_plan", "risk", "unavailable_reasons")})
    missed = false_positive = None
    sufficient = prediction["retained"] and rank <= max(policy.top_k)
    if outcome.status == "AVAILABLE" and outcome.hit is True and not sufficient:
        reason = "NOT_RETAINED" if not prediction["retained"] else "BELOW_RESEARCH_TOP_K"
        missed = MissedWinnerRecord(snapshot.snapshot_id, source["symbol"], outcome.horizon, reason, evidence, canonical(outcome))
    strong_forecast = bool(probabilities and probabilities.get("upside_probability", 0.) >= policy.strong_upside_probability)
    if outcome.status == "AVAILABLE" and outcome.realized_class == "DOWNSIDE" and (prediction["retained"] or strong_forecast):
        false_positive = FalsePositiveRecord(snapshot.snapshot_id, source["symbol"], outcome.horizon,
            evidence, canonical(outcome), source["risk"].get("veto") is True)
    return record, missed, false_positive


def prediction_ranks(snapshots):
    """Rank ALL frozen predictions, including ones with missing forward labels."""
    cohorts = {}
    for snapshot in snapshots:
        p = snapshot.payload()
        cohorts.setdefault(p["evaluation_time"], []).append((snapshot.snapshot_id, p))
    ranks = {}
    for rows in cohorts.values():
        rows.sort(key=lambda pair: (-pair[1]["discovery"]["score"], -pair[1]["discovery"]["coverage"], pair[1]["symbol"]))
        if len({p["symbol"] for _, p in rows}) != len(rows):
            raise ValueError("Duplicate symbol in evaluation cohort")
        for index, (identity, _) in enumerate(rows, 1):
            ranks[identity] = (index, len(rows))
    return ranks
