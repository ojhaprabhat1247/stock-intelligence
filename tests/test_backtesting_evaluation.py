from dataclasses import asdict, replace
from datetime import timedelta
import json
from math import log

import pytest

from app.backtesting.archives import FeatureArchive
from app.backtesting.evaluator import evaluate_snapshot, prediction_ranks
from app.backtesting.labels import build_labels, realized_class, OutcomeStore
from app.backtesting.metrics import forecast_metrics, discovery_metrics, aggregate_metrics
from app.backtesting.models import ReplaySnapshot, ForwardOutcome, EvaluationRecord, canonical, utc
from app.backtesting.policy import LABEL_POLICY, HorizonPolicy
from tests.test_backtesting_replay import bars, archive, request, snapshot, calendar

SHORT_POLICY = replace(LABEL_POLICY, version="test-label-v1", horizons=(HorizonPolicy("short_term", 2, .05),), top_k=(1, 2))


def label_fixture():
    frame, market = bars(), bars()
    for offset, values in enumerate(((100, 101, 99, 100), (100, 115, 95, 110), (110, 120, 90, 105)), 65):
        frame.loc[frame.index[offset], ["Open", "High", "Low", "Close"]] = values
    for offset, close in enumerate((200, 202, 204), 65):
        market.loc[market.index[offset], ["Open", "High", "Low", "Close"]] = [close, close + 1, close - 1, close]
    sources = (archive(frame=frame), archive("^NSEI", market))
    snap = snapshot(store=FeatureArchive(sources))
    return snap, OutcomeStore(sources), utc(frame.available_at.iloc[67]), frame, market


def test_forward_return_benchmark_excess_mfe_mae_drawdown_and_time():
    snap, store, end, *_ = label_fixture()
    label, = build_labels(snap, store, as_of=end, policy=SHORT_POLICY)
    assert label.status == "AVAILABLE"
    assert label.forward_return == pytest.approx(.05)
    assert label.benchmark_forward_return == pytest.approx(.02)
    assert label.excess_return == pytest.approx(.03)
    assert label.mfe == pytest.approx(.2) and label.mae == pytest.approx(-.1)
    assert label.max_drawdown == pytest.approx(105 / 110 - 1)
    assert label.realized_class == "UPSIDE" and label.hit is True
    assert label.time_to_threshold == 1 and label.threshold_at < label.end_at


@pytest.mark.parametrize("failure", ["IMMATURE", "GAP", "PRICE_BASIS", "ANCHOR_REVISION", "INTRADAY"])
def test_unavailable_labels_not_fabricated(failure):
    snap, store, end, frame, market = label_fixture()
    if failure == "IMMATURE":
        end = utc(frame.available_at.iloc[66])
    elif failure == "GAP":
        store = OutcomeStore((archive(frame=frame.drop(frame.index[66])), archive("^NSEI", market)))
    elif failure == "PRICE_BASIS":
        store = OutcomeStore((replace(archive(frame=frame), price_basis="DIFFERENT"), archive("^NSEI", market)))
    elif failure == "ANCHOR_REVISION":
        frame.loc[frame.index[65], "Close"] = 100.5
        store = OutcomeStore((archive(frame=frame), archive("^NSEI", market)))
    else:
        snap = ReplaySnapshot.freeze({**snap.payload(), "interval": "5m"})
    label, = build_labels(snap, store, as_of=end, policy=SHORT_POLICY)
    assert label.status == "UNAVAILABLE" and label.forward_return is None and label.realized_class is None


def test_daily_labels_use_sessions_not_calendar_days():
    snap, store, end, frame, _ = label_fixture()
    # Thursday prediction, Friday session 1, Monday session 2.
    assert request().evaluation_times[0].weekday() == 3
    label, = build_labels(snap, store, as_of=end, policy=SHORT_POLICY)
    assert label.sessions == 2 and label.end_at.weekday() == 0
    assert (label.end_at.date() - label.evaluation_time.date()).days == 4


def test_labels_require_frozen_snapshot_before_price_access():
    class Forbidden:
        def load(self, symbol):
            raise AssertionError("Future data accessed before snapshot")
    with pytest.raises(TypeError, match="Frozen"):
        build_labels({}, Forbidden(), as_of=request().evaluation_times[0])


@pytest.mark.parametrize("value,expected", [(.05, "UPSIDE"), (-.05, "DOWNSIDE"), (0., "NEUTRAL"), (.049, "NEUTRAL"), (-.049, "NEUTRAL")])
def test_realized_class_explicit_deterministic_thresholds(value, expected):
    assert realized_class(value, .05) == realized_class(value, .05) == expected


def test_default_horizons_align_with_forecast_session_contract():
    from app.forecasting.policy import HORIZONS
    assert [(h.sessions, h.threshold) for h in LABEL_POLICY.horizons] == [(20, .05), (63, .10), (252, .20)]
    for h in LABEL_POLICY.horizons:
        assert h.sessions == HORIZONS[h.name.upper()]["evaluation_sessions"]


def test_missing_benchmark_does_not_invent_excess_or_winner():
    snap, _, end, frame, _ = label_fixture()
    label, = build_labels(snap, OutcomeStore((archive(frame=frame),)), as_of=end, policy=SHORT_POLICY)
    assert label.status == "AVAILABLE" and label.forward_return is not None
    assert label.excess_return is None and label.hit is None


def row(symbol="A", *, probabilities=(.7, .2, .1), actual="UPSIDE", hit=True, retained=True, rank=1, size=3):
    return {"prediction": {"probabilities": dict(zip(("upside_probability", "neutral_probability", "downside_probability"), probabilities)),
        "confidence": 60., "coverage": 70., "retained": retained, "rank": rank, "cohort_size": size,
        "rank_percentile": (size - rank + 1) / size, "decision_state": "WATCH", "execution_eligible": False},
        "outcome": {"symbol": symbol, "evaluation_time": request().evaluation_times[0].isoformat(),
            "status": "AVAILABLE", "realized_class": actual, "hit": hit, "forward_return": .1 if hit else -.1,
            "threshold_at": (request().evaluation_times[0] + timedelta(days=10)).isoformat() if hit else None}}


def test_brier_log_loss_confusion_calibration_buckets_ece_and_sharpness_exact():
    values = [row(), row("B", probabilities=(.2, .5, .3), actual="DOWNSIDE", hit=False)]
    metrics = forecast_metrics(values)
    assert metrics["brier_score_sum_over_classes"] == pytest.approx((.14 + .78) / 2)
    assert metrics["multiclass_log_loss"] == pytest.approx(-(log(.7) + log(.3)) / 2)
    assert metrics["confusion_matrix_actual_by_predicted"]["UPSIDE"]["UPSIDE"] == 1
    assert metrics["confusion_matrix_actual_by_predicted"]["DOWNSIDE"]["NEUTRAL"] == 1
    assert metrics["three_class_accuracy"] == .5 and metrics["directional_accuracy"] == 1.
    assert metrics["ece_top_label"] == pytest.approx(.4)
    assert metrics["sharpness_mean_max_probability"] == pytest.approx(.6)
    assert metrics["calibration_buckets"]["UPSIDE"][7]["count"] == 1
    assert metrics["calibration_buckets"]["UPSIDE"][7]["observed_frequency"] == 1.
    assert metrics["calibration_buckets"]["UPSIDE"][2]["observed_frequency"] == 0.
    assert metrics["classwise_ece"]["UPSIDE"] == pytest.approx(.25)


def test_zero_probability_log_loss_finite_and_empty_metrics_null():
    result = forecast_metrics([row(probabilities=(0., 0., 1.), actual="UPSIDE")])
    assert result["multiclass_log_loss"] == pytest.approx(-log(LABEL_POLICY.log_loss_floor))
    assert result["brier_score_sum_over_classes"] == 2.
    assert forecast_metrics([])["brier_score_sum_over_classes"] is None


def test_invalid_forecast_distribution_rejected():
    with pytest.raises(ValueError):
        forecast_metrics([row(probabilities=(.8, .8, .8))])


def test_discovery_top_k_precision_recall_misses_and_false_positives():
    values = [row("A", rank=1), row("B", retained=False, rank=3),
        row("C", actual="DOWNSIDE", hit=False, rank=2)]
    result = discovery_metrics(values, SHORT_POLICY)
    assert result["candidate_precision"] == .5
    assert result["winner_recall"] == .5 and result["missed_winner_rate"] == .5
    assert result["top_k"]["1"]["winner_recall"] == .5
    assert result["top_k"]["2"]["winner_recall"] == .5
    assert result["false_positive_count"] == 1 and result["false_positive_rate_among_downside"] == 1.
    assert result["retained_candidate_outcomes"] == {"UPSIDE": 1, "DOWNSIDE": 1}
    assert result["detection"][0]["time_to_detection_days"] == 0
    assert result["detection"][0]["lead_time_before_threshold_days"] == 10


def test_hiding_all_candidates_destroys_recall():
    result = discovery_metrics([row(retained=False)], SHORT_POLICY)
    assert result["candidate_precision"] is None and result["winner_recall"] == 0
    assert result["missed_winner_rate"] == 1


def test_ranking_order_invariant_and_unlabelled_symbols_keep_their_rank():
    snap = snapshot()
    values = []
    for symbol, score in (("C", 60.), ("B", 60.), ("A", 80.)):
        p = snap.payload()
        p["symbol"] = symbol
        p["discovery"]["score"] = score
        values.append(ReplaySnapshot.freeze(p))
    ranks = prediction_ranks(values)
    assert ranks == prediction_ranks(list(reversed(values)))
    assert ranks[values[-1].snapshot_id] == (1, 3)
    assert ranks[values[1].snapshot_id] == (2, 3)
    outcome = ForwardOutcome(values[1].snapshot_id, "B", request().evaluation_times[0], "short_term", SHORT_POLICY.version,
        status="AVAILABLE", forward_return=.1, realized_class="UPSIDE", hit=True)
    record, _, _ = evaluate_snapshot(values[1], outcome, rank=2, cohort_size=3, policy=SHORT_POLICY)
    assert discovery_metrics([record.payload()], SHORT_POLICY)["top_k"]["1"]["winner_recall"] == 0.


@pytest.mark.parametrize("kind", ["MISSED", "LOW_RANK", "FALSE_POSITIVE", "WATCH_NEUTRAL"])
def test_error_records_keep_evidence_and_realized_outcomes_separate(kind):
    p = snapshot().payload()
    p["discovery"]["retained"] = kind != "MISSED"
    p["decision_state"] = "WATCH"
    p["risk"]["veto"] = True
    snap = ReplaySnapshot.freeze(p)
    label = ForwardOutcome(snap.snapshot_id, "TEST", request().evaluation_times[0], "short_term", SHORT_POLICY.version,
        status="AVAILABLE", forward_return=-.1 if kind == "FALSE_POSITIVE" else .1,
        realized_class="DOWNSIDE" if kind == "FALSE_POSITIVE" else "NEUTRAL" if kind == "WATCH_NEUTRAL" else "UPSIDE",
        hit=kind in {"MISSED", "LOW_RANK"})
    record, missed, false = evaluate_snapshot(snap, label, rank=3 if kind == "LOW_RANK" else 1, cohort_size=3, policy=SHORT_POLICY)
    assert record.payload()["prediction"]["execution_eligible"] is False
    if kind in {"MISSED", "LOW_RANK"}:
        assert missed and "forward_return" not in missed.evidence_at_t_json
        assert json.loads(missed.outcome_json)["forward_return"] == .1
    elif kind == "FALSE_POSITIVE":
        assert false and false.risk_gate_blocked_at_t
        assert false.risk_gate_saved_system == "NOT_ESTABLISHED_NO_FILL_SIMULATION"
        assert false.entry_condition_ever_valid == "NOT_EVALUATED_NO_FILL_SIMULATION"
    else:
        assert missed is None and false is None


def test_outcome_identity_mismatch_rejected():
    snap = snapshot()
    outcome = ForwardOutcome("different", "TEST", request().evaluation_times[0], "short_term", SHORT_POLICY.version)
    with pytest.raises(ValueError, match="reference"):
        evaluate_snapshot(snap, outcome, rank=1, cohort_size=1, policy=SHORT_POLICY)


def test_all_three_session_horizons_mature_when_sufficient_data_exists():
    frame = bars(330)
    sources = (archive(frame=frame), archive("^NSEI", frame))
    snap = snapshot(store=FeatureArchive(sources))
    labels = build_labels(snap, OutcomeStore(sources), as_of=utc(frame.available_at.iloc[-1]))
    assert [l.sessions for l in labels] == [20, 63, 252]
    assert all(l.status == "AVAILABLE" for l in labels)


def test_stratified_metrics_and_decision_states_keep_watch_separate():
    records = []
    for index, confidence in enumerate((10., 30., 60., 90.)):
        value = row(str(index))
        value["prediction"]["confidence"] = confidence
        value["outcome"]["reason"] = None
        records.append(EvaluationRecord(str(index), str(index), request().evaluation_times[0], "short_term", canonical(value)))
    output = aggregate_metrics(records, (), requested_events=4, snapshot_count=4, policy=SHORT_POLICY).payload()
    horizon = output["horizons"]["short_term"]
    assert [m["sample_count"] for m in horizon["stratified"]["confidence"].values()] == [1, 1, 1, 1]
    assert horizon["decision_states"]["WATCH"]["realized_classes"] == {"UPSIDE": 4}
    assert horizon["decision_states"]["WATCH"]["fills_or_pnl"] == "NOT_SIMULATED"
