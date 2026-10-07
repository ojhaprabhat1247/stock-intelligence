"""Synthetic infrastructure checks only; these never establish predictive quality."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from math import log, nextafter

import pytest

from app.backtesting.models import (EvaluationWindow, ForwardOutcome, ReplaySnapshot,
    TimeSplit, WalkForwardFold, canonical, digest, utc)
from app.backtesting.policy import LABEL_POLICY
from app.evaluation.calibration import fit_platt
from app.evaluation.dataset import build_dataset
from app.evaluation.forecast_evaluation import load_run, main
from app.evaluation.metrics import binary_metrics
from app.evaluation.policy import EvaluationPolicy
from app.evaluation.report import evaluate, evaluate_walk_forward
from app.evaluation.temporal import partition

AT = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
AS_OF = datetime(2027, 1, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr("app.technical_v2.bars.is_trading_day", lambda d, e: d.weekday() < 5)
    monkeypatch.setattr("app.technical_v2.bars.get_special_session", lambda d, e: None)
    monkeypatch.setattr("app.backtesting.labels.is_trading_day", lambda d, e: d.weekday() < 5)


def observation(index=0, *, at=AT, probability=.7, actual="UPSIDE", horizon="short_term", sector=None):
    h = next(h for h in LABEL_POLICY.horizons if h.name == horizon)
    forecast = {"mode": "HISTORICAL_REPLAY", "symbol": f"S{index}", "evaluation_time": at,
        "engine_version": "forecast-v1.0", "policy_version": "forecast-prior-v1.0",
        horizon: {"probability_estimate": {"upside_probability": probability,
            "neutral_probability": (1 - probability) / 2, "downside_probability": (1 - probability) / 2},
            "confidence": 70., "coverage": 60., "calibration_status": "HEURISTIC_PRIOR",
            "evaluation_contract": {"label_eligible": True, "forward_sessions": h.sessions,
                "outcome": "SIMPLE_CLOSE_TO_CLOSE_RETURN", "neutral_band_pct": [-h.threshold * 100, h.threshold * 100]},
            "confidence_components": {"regime": "BULLISH"}}}
    observed = at - timedelta(hours=2)
    payload = {"run_id": "synthetic-evaluation", "symbol": f"S{index}", "evaluation_time": at,
        "mode": "HISTORICAL_REPLAY", "forecast": forecast,
        "discovery": {"state": "WATCH", "symbol": f"S{index}", "evaluation_time": at},
        "reference": {"comparable_prices_verified": True}, "exchange": "NSE",
        "input_source_versions": {"stock": {"revision_status": "VERIFIED_ARCHIVED_VERSIONS"}},
        "market_data_endpoint": {"stock": {"last_completed_at": observed, "last_available_at": observed}},
        "sector_classification": sector or {"sector_id": "TODAYS_SECTOR", "historical_verified": False}}
    snap = ReplaySnapshot.freeze(payload)
    day, sessions = at.date(), 0
    while sessions < h.sessions:
        day += timedelta(days=1)
        sessions += day.weekday() < 5
    end = datetime(day.year, day.month, day.day, 10, tzinfo=timezone.utc)
    forward = h.threshold + .01 if actual == "UPSIDE" else -h.threshold - .01 if actual == "DOWNSIDE" else 0.
    label = ForwardOutcome(snap.snapshot_id, f"S{index}", at, horizon, LABEL_POLICY.version,
        status="AVAILABLE", sessions=h.sessions, end_at=end, label_available_at=end + timedelta(minutes=1),
        forward_return=forward, benchmark_forward_return=0., excess_return=forward,
        realized_class=actual, hit=actual == "UPSIDE", source_versions_json=canonical({"stock": "synthetic"}))
    return snap, label


def dataset(observations=None, **options):
    values = observations if observations is not None else [observation()]
    return build_dataset([s for s, _ in values], [l for _, l in values], as_of=AS_OF, **options)


def split():
    def at(month, day=1):
        return datetime(2026, month, day, 23, tzinfo=timezone.utc)
    return TimeSplit(EvaluationWindow(AT, at(2), at(3, 15)),
        EvaluationWindow(at(4) - timedelta(days=1), at(4, 30), at(6, 15)),
        EvaluationWindow(at(7) - timedelta(days=1), at(7, 31), at(9, 15)))


def candidate_data():
    observations = []
    for index in range(240):
        p = .15 + (index % 20) * .035
        actual = "UPSIDE" if index % 10 < 4 + (index % 3) else "DOWNSIDE"
        observations.append(observation(index, probability=p, actual=actual))
    for index, month in ((241, 4), (242, 7)):
        observations.append(observation(index, at=AT.replace(month=month), probability=.8))
    return dataset(observations)


def report(data=None, **options):
    return evaluate(data or dataset(), generated_at=AS_OF, **options)


def test_perfect_brier_and_wrong_confident_penalty():
    assert binary_metrics([0., 1.], [0, 1])["brier_score"] == 0
    wrong = binary_metrics([0., 1.], [1, 0])
    assert wrong["brier_score"] == 1 and wrong["log_loss"] > 30


def test_log_loss_clipping_stable_at_endpoints():
    result = binary_metrics([0., 1.], [1, 0])
    assert result["log_loss"] == pytest.approx(-log(1e-15), rel=.001)
    assert binary_metrics([.5], [1])["log_loss"] == pytest.approx(log(2))


def test_ece_mce_and_observed_frequency_exact():
    result = binary_metrics([.7, .7, .2, .2], [1, 0, 0, 0])
    assert result["ece"] == pytest.approx(.2)
    assert result["mce"] == pytest.approx(.2)
    assert result["calibration_buckets"][7]["observed_frequency"] == .5
    assert result == binary_metrics([.7, .7, .2, .2], [1, 0, 0, 0])


def test_empty_buckets_and_empty_metrics_visible():
    empty = binary_metrics([], [])
    assert len(empty["calibration_buckets"]) == 10
    assert all(b["count"] == 0 and b["observed_frequency"] is None for b in empty["calibration_buckets"])
    assert empty["brier_score"] is None and empty["sample_state"] == "INSUFFICIENT"


@pytest.mark.parametrize("n,state", [(0, "INSUFFICIENT"), (19, "INSUFFICIENT"), (20, "LOW_SAMPLE"), (99, "LOW_SAMPLE"), (100, "SUFFICIENT")])
def test_minimum_sample_states(n, state):
    assert binary_metrics([.5] * n, [1] * n)["sample_state"] == state


def test_probability_boundaries_and_bucket_policy():
    result = binary_metrics([0., .1, .9, 1.], [0, 0, 1, 1])
    assert [b["count"] for b in result["calibration_buckets"]] == [1, 1, 0, 0, 0, 0, 0, 0, 0, 2]
    assert result["calibration_buckets"][-1]["upper_inclusive"]
    assert len(binary_metrics([.5], [1], policy=EvaluationPolicy(bins=5))["calibration_buckets"]) == 5


def test_configurable_decimal_boundary_routes_consistently_with_published_edges():
    from app.backtesting.metrics import forecast_metrics
    result = binary_metrics([.58, nextafter(.58, 0.), 1.], [1, 0, 1], policy=EvaluationPolicy(bins=100))
    assert result["calibration_buckets"][57]["count"] == 1
    assert result["calibration_buckets"][58]["count"] == 1
    assert result["calibration_buckets"][99]["count"] == 1
    row = {"prediction": {"probabilities": dict(upside_probability=.58, neutral_probability=.21, downside_probability=.21)},
           "outcome": {"status": "AVAILABLE", "realized_class": "UPSIDE"}}
    reused = report(dataset([observation(probability=.58)]), policy=EvaluationPolicy(bins=100),
                    horizon="short_term")["horizons"]["short_term"]["splits"]["ALL"]["RAW_HEURISTIC_PRIOR"]["multiclass"]
    assert reused["brier_score_sum_over_classes"] == pytest.approx(forecast_metrics([row])["brier_score_sum_over_classes"])
    assert reused["calibration_buckets"]["UPSIDE"][58]["count"] == 1
    assert reused["top_label_calibration_buckets"][58]["count"] == 1


@pytest.mark.parametrize("value", [-.01, 1.01, float("nan"), float("inf"), True, None, "0.5"])
def test_invalid_probability_rejected(value):
    with pytest.raises(ValueError):
        binary_metrics([value], [1])


def test_invalid_lengths_and_outcomes_rejected():
    with pytest.raises(ValueError):
        binary_metrics([.5], [])
    with pytest.raises(ValueError):
        binary_metrics([.5], [2])


def test_confusion_precision_recall_specificity_fpr():
    result = binary_metrics([.9, .8, .2, .1], [1, 0, 1, 0])["threshold_metrics"][0]
    assert {k: result[k] for k in ("tp", "fp", "tn", "fn")} == dict(tp=1, fp=1, tn=1, fn=1)
    assert all(result[k] == .5 for k in ("precision", "recall", "specificity", "false_positive_rate", "accuracy"))


def test_zero_division_undefined_is_null():
    result = binary_metrics([.1], [0])["threshold_metrics"][0]
    assert result["precision"] is None and result["recall"] is None
    assert result["false_positive_rate"] == 0.


def test_brier_skill_uses_explicit_frozen_baseline_and_no_weight_argument():
    result = binary_metrics([0., 1.], [0, 1], baseline_probability=.5)
    assert result["brier_skill_score"] == 1 and result["weighting"] == "UNWEIGHTED"
    assert binary_metrics([1.], [1], baseline_probability=1.)["brier_skill_score"] is None
    with pytest.raises(TypeError):
        binary_metrics([.5], [1], weights=[2])


@pytest.mark.parametrize("horizon", ["short_term", "medium_term", "long_term"])
def test_required_horizon_sessions_enforced(horizon):
    snap, label = observation(horizon=horizon)
    assert len(dataset([(snap, label)]).rows()) == 1
    with pytest.raises(ValueError, match="maturity"):
        dataset([(snap, replace(label, sessions=label.sessions - 1))])
    with pytest.raises(ValueError, match="required forward horizon"):
        dataset([(snap, replace(label, end_at=label.end_at - timedelta(days=1)))])


def test_immature_label_excluded_even_when_status_available():
    snap, label = observation()
    value = build_dataset([snap], [label], as_of=label.end_at)
    assert not value.rows()
    assert "HORIZON_NOT_MATURE_AS_OF" in value.exclusions_json
    unavailable = dataset([(snap, replace(label, status="UNAVAILABLE", reason="HORIZON_NOT_MATURE"))])
    assert not unavailable.rows()


@pytest.mark.parametrize("field", ["end_at", "label_available_at"])
def test_forecast_label_time_ordering(field):
    snap, label = observation()
    with pytest.raises(ValueError, match="ordering"):
        dataset([(snap, replace(label, **{field: AT}))])


@pytest.mark.parametrize("field,value", [("symbol", "OTHER"), ("evaluation_time", AT + timedelta(days=1)),
    ("snapshot_id", "other"), ("policy_version", "other"), ("horizon", "other")])
def test_join_identity_rejected(field, value):
    snap, label = observation()
    with pytest.raises(ValueError):
        dataset([(snap, replace(label, **{field: value}))])


def test_duplicate_forecasts_and_labels_rejected():
    snap, label = observation()
    with pytest.raises(ValueError, match="Duplicate"):
        build_dataset([snap, snap], [label], as_of=AS_OF)
    with pytest.raises(ValueError, match="Duplicate"):
        build_dataset([snap], [label, label], as_of=AS_OF)


def test_unverified_bars_and_price_basis_fail_closed():
    snap, label = observation()
    for field, change, reason in (("input_source_versions", {"stock": {"revision_status": "UNVERIFIED_CURRENT_VINTAGE"}}, "HISTORICAL_BAR_VERSIONS_UNVERIFIED"),
                                  ("reference", {"comparable_prices_verified": False}, "PRICE_BASIS_COMPARABILITY_UNVERIFIED")):
        payload = snap.payload()
        payload[field] = change
        altered = ReplaySnapshot.freeze(payload)
        value = dataset([(altered, replace(label, snapshot_id=altered.snapshot_id))])
        assert not value.rows() and reason in value.exclusions_json


def test_no_current_sector_substitution_and_causal_regime():
    snap, label = observation()
    output = report(dataset([(snap, label)]))["horizons"]["short_term"]["splits"]["ALL"]["slices"]
    assert output["sector"]["state"] == "UNAVAILABLE"
    assert output["sector"]["groups"] == {}
    assert "BULLISH" in output["regime"]["groups"]
    payload = snap.payload()
    payload["market_data_endpoint"]["stock"]["last_available_at"] = AT + timedelta(days=1)
    altered = ReplaySnapshot.freeze(payload)
    assert dataset([(altered, replace(label, snapshot_id=altered.snapshot_id))]).rows()[0]["prediction"]["regime"] is None


def test_verified_sector_and_future_sector_unavailable():
    sector = {"symbol": "S0", "sector_id": "IT", "scheme": "NSE", "source": "FIXTURE", "version": "1",
        "observed_at": AT - timedelta(days=1), "available_at": AT,
        "valid_from": AT - timedelta(days=1), "valid_until": AT + timedelta(days=1), "historical_verified": True}
    assert dataset([observation(sector=sector)]).rows()[0]["prediction"]["sector"] == "NSE:IT"
    sector["available_at"] = AT + timedelta(seconds=1)
    assert dataset([observation(sector=sector)]).rows()[0]["prediction"]["sector"] is None


def test_future_outcomes_cannot_change_frozen_features_or_production_object():
    from app.forecasting.models import ForecastDistribution, ForecastHorizon, ForecastResult
    production = ForecastResult(ForecastHorizon.SHORT_TERM, probability_estimate=ForecastDistribution(.7, .15, .15))
    before = canonical(production)
    snap, label = observation()
    frozen = snap.payload_json
    first = dataset([(snap, label)]).rows()[0]["prediction"]
    changed = replace(label, forward_return=-.1, excess_return=-.1, realized_class="DOWNSIDE", hit=False)
    second = dataset([(snap, changed)]).rows()[0]["prediction"]
    assert first == second and snap.payload_json == frozen and canonical(production) == before
    with pytest.raises(ValueError, match="Outcome"):
        ReplaySnapshot.freeze({**snap.payload(), "labels": [canonical(label)]})


def test_dataset_and_report_deterministic_and_input_order_invariant():
    observations = [observation(i, probability=.1 + i / 100) for i in range(8)]
    first, second = dataset(observations), dataset(list(reversed(observations)))
    assert first.fingerprint == second.fingerprint
    assert canonical(report(first)) == canonical(report(second))
    later = evaluate(first, generated_at=AS_OF + timedelta(days=1))
    assert report(first)["result_fingerprint"] == later["result_fingerprint"]


def test_fingerprint_changes_with_labels_policy_and_asof():
    snap, label = observation()
    original = dataset([(snap, label)])
    assert original.fingerprint != dataset([(snap, replace(label, source_versions_json='{"revision":"2"}'))]).fingerprint
    assert original.fingerprint != build_dataset([snap], [label], as_of=AS_OF + timedelta(days=1)).fingerprint
    assert report(original)["result_fingerprint"] != report(original, policy=EvaluationPolicy(bins=5))["result_fingerprint"]


def test_chronological_partition_no_shuffle_and_maturity_purge():
    data = candidate_data()
    groups, excluded = partition(list(reversed(data.rows())), split())
    assert [len(groups[k]) for k in ("TRAIN", "VALIDATION", "TEST")] == [240, 1, 1]
    assert not excluded
    assert max(utc(r["evaluation_time"]) for r in groups["TRAIN"]) < min(utc(r["evaluation_time"]) for r in groups["VALIDATION"])
    snap, label = observation()
    delayed = dataset([(snap, replace(label, label_available_at=AT.replace(month=4)))])
    purged, exclusions = partition(delayed.rows(), split())
    assert not purged["TRAIN"] and exclusions[0]["reason"] == "LABEL_AFTER_SPLIT_MATURITY_CUTOFF"


def test_time_split_requires_explicit_purge_and_no_overlap():
    good = split()
    with pytest.raises(ValueError, match="purge"):
        TimeSplit(replace(good.train, labels_end=None), good.validation, good.test)
    with pytest.raises(ValueError, match="overlap"):
        TimeSplit(good.validation, good.train, good.test)
    with pytest.raises(TypeError, match="shuffled"):
        partition([], "random")


def test_platt_train_only_and_validation_test_outcomes_do_not_affect_fit():
    data = candidate_data()
    before = data.rows_json
    candidate = fit_platt(data, split(), horizon="short_term")
    assert candidate.status == "FITTED_RESEARCH_ONLY" and candidate.train_count == 240
    rows = data.rows()
    for row in rows:
        if utc(row["evaluation_time"]).month in (4, 7):
            row["outcome"]["realized_class"] = "DOWNSIDE"
            row["forecast_target_class"] = "DOWNSIDE"
            row["prediction"]["probabilities"] = dict(upside_probability=.01, neutral_probability=.49, downside_probability=.5)
    altered = replace(data, rows_json=canonical(rows))
    assert candidate == fit_platt(altered, split(), horizon="short_term")
    assert data.rows_json == before and candidate.production_authority is False
    assert all(0 <= p <= 1 for p in candidate.predict([0., .3, 1.]))


def test_insufficient_and_degenerate_calibrator_fail_closed():
    insufficient = fit_platt(dataset(), split(), horizon="short_term")
    assert insufficient.status == "INSUFFICIENT_DATA"
    with pytest.raises(ValueError, match="Unfitted"):
        insufficient.predict([.5])
    single_class = dataset([observation(i) for i in range(220)])
    assert fit_platt(single_class, split(), horizon="short_term").status == "INSUFFICIENT_DATA"


def test_fit_cutoff_before_validation_and_walk_forward_freeze():
    good = split()
    with pytest.raises(ValueError, match="cutoff"):
        fit_platt(candidate_data(), good, horizon="short_term", frozen_at=good.validation.start)
    with pytest.raises(ValueError, match="cutoff"):
        fit_platt(candidate_data(), good, horizon="short_term", frozen_at=good.train.end)


def test_raw_and_research_candidate_separated_train_baseline_only():
    data = candidate_data()
    output = report(data, split=split(), candidate="platt", horizon="short_term")
    splits = output["horizons"]["short_term"]["splits"]
    assert "RESEARCH_CALIBRATED_CANDIDATE" not in splits["TRAIN"]
    for name in ("VALIDATION", "TEST"):
        assert splits[name]["RESEARCH_CALIBRATED_CANDIDATE"]["research_only"] is True
        raw = splits[name]["RAW_HEURISTIC_PRIOR"]["binary_by_class"]["UPSIDE"]
        candidate = splits[name]["RESEARCH_CALIBRATED_CANDIDATE"]["metrics"]
        assert raw["baseline_probability"] == candidate["baseline_probability"]
        assert raw["mean_predicted_probability"] == .8
    assert data.rows()[0]["prediction"]["calibration_status"] == "HEURISTIC_PRIOR"


def test_walk_forward_fold_isolation_and_ordering():
    good = split()
    first = WalkForwardFold(0, good, good.train.labels_end)
    second_split = TimeSplit(EvaluationWindow(good.train.start, good.validation.end, good.validation.labels_end),
        good.test, EvaluationWindow(AT.replace(month=10), AT.replace(month=10, day=31), AS_OF))
    second = WalkForwardFold(1, second_split, good.validation.labels_end)
    result = evaluate_walk_forward(candidate_data(), (first, second), generated_at=AS_OF, candidate="platt")
    candidates = [f["evaluation"]["horizons"]["short_term"]["research_candidate"] for f in result["folds"]]
    assert [c.train_count for c in candidates] == [240, 241]
    assert candidates[0].train_fingerprint != candidates[1].train_fingerprint
    with pytest.raises(ValueError, match="ordering"):
        evaluate_walk_forward(candidate_data(), (second, first), generated_at=AS_OF)


def test_report_maturity_coverage_and_missing_dimensions():
    snap, label = observation()
    data = dataset([(snap, replace(label, status="UNAVAILABLE", reason="HORIZON_NOT_MATURE"))])
    output = report(data)
    raw = output["horizons"]["short_term"]["splits"]["ALL"]["RAW_HEURISTIC_PRIOR"]
    assert raw["eligible_forecast_count"] == 1 and raw["coverage"] == 0
    assert output["status"] == "INSUFFICIENT_DATA"


def test_existing_replay_forecast_and_all_production_outputs_unchanged(monkeypatch):
    from test_backtesting_replay import snapshot, bars, archive
    from app.backtesting.archives import FeatureArchive
    from app.backtesting.labels import build_labels, OutcomeStore
    frame = bars(330)
    monkeypatch.setattr("app.technical_v2.bars.get_calendar", lambda e, y: {
        "verified": True, "verified_at": "2025-01-01T00:00:00+00:00", "source": "SYNTHETIC_CALENDAR"})
    sources = (archive(frame=frame), archive("^NSEI", frame))
    frozen = snapshot(store=FeatureArchive(sources))
    before = frozen.payload_json
    cutoff = utc(frame.available_at.iloc[-1])
    labels = build_labels(frozen, OutcomeStore(sources), as_of=cutoff)
    data = build_dataset([frozen], labels, as_of=cutoff)
    evaluate(data, generated_at=cutoff)
    assert frozen.payload_json == before
    for name in ("forecast", "decision", "discovery", "technical", "valuation", "fundamental"):
        assert canonical(frozen.payload()[name]) == canonical(json.loads(before)[name])


def write_run(path, observations=()):
    path.mkdir()
    config = {"label_policy": json.loads(canonical(LABEL_POLICY)), "labels_as_of": AS_OF.isoformat(), "code": {"git_commit": "synthetic"}}
    manifest = {"run_id": path.name, "status": "COMPLETED", "configuration": config,
        "configuration_hash": digest(config), "replay_snapshot_count": len(observations),
        "forward_label_count": len(observations), "failure_count": 0, "symbols": ["S0"], "evaluation_schedule": [AT.isoformat()]}
    (path / "manifest.json").write_text(canonical(manifest), encoding="utf-8")
    (path / "replay_snapshots.jsonl").write_text("\n".join(canonical({"snapshot_id": s.snapshot_id, "payload": s.payload()}) for s, _ in observations), encoding="utf-8")
    (path / "forward_labels.jsonl").write_text("\n".join(canonical(l) for _, l in observations), encoding="utf-8")


def test_cli_read_only_json_and_no_overwrite(tmp_path):
    path = tmp_path / "run"
    write_run(path, [observation()])
    before = {p.name: p.read_bytes() for p in path.iterdir()}
    out = tmp_path / "report.json"
    argv = ["--run-directory", str(path), "--generated-at", AS_OF.isoformat(), "--output", str(out), "--horizon", "short_term"]
    assert main(argv) == 0
    assert json.loads(out.read_text())["status"] == "INSUFFICIENT_DATA"
    assert before == {p.name: p.read_bytes() for p in path.iterdir()}
    with pytest.raises(SystemExit):
        main(argv)
    with pytest.raises(SystemExit):
        main(argv[:-4] + ["--output", str(path / "new.json")])


def test_cli_empty_real_run_fails_closed(tmp_path):
    path = tmp_path / "empty"
    write_run(path)
    data, _, _ = load_run(path)
    assert report(data)["status"] == "INSUFFICIENT_DATA" and not data.rows()


def test_report_requires_explicit_split_for_calibration_and_matching_policy():
    with pytest.raises(ValueError, match="explicit chronological"):
        report(candidate="platt")
    with pytest.raises(ValueError, match="policy mismatch"):
        report(label_policy=replace(LABEL_POLICY, version="other"))
    with pytest.raises(ValueError, match="generation"):
        evaluate(dataset(), generated_at=AT)


def test_label_return_consistency_and_invalid_distribution():
    snap, label = observation()
    for changed in (replace(label, excess_return=.9), replace(label, realized_class="DOWNSIDE"), replace(label, hit=False)):
        with pytest.raises(ValueError):
            dataset([(snap, changed)])
    payload = snap.payload()
    payload["forecast"]["short_term"]["probability_estimate"]["upside_probability"] = 2.
    altered = ReplaySnapshot.freeze(payload)
    with pytest.raises(ValueError, match="distribution"):
        dataset([(altered, replace(label, snapshot_id=altered.snapshot_id))])


def test_frozen_band_target_differs_from_discovery_label_and_boundaries_inclusive():
    snap, label = observation()
    payload = snap.payload()
    payload["forecast"]["short_term"]["evaluation_contract"]["neutral_band_pct"] = [-10., 10.]
    changed = ReplaySnapshot.freeze(payload)
    label = replace(label, snapshot_id=changed.snapshot_id)
    row = dataset([(changed, label)]).rows()[0]
    assert row["outcome"]["realized_class"] == "UPSIDE" and row["forecast_target_class"] == "NEUTRAL"
    for forward, target in ((.1, "NEUTRAL"), (-.1, "NEUTRAL"), (.101, "UPSIDE"), (-.101, "DOWNSIDE")):
        actual = "UPSIDE" if forward > 0 else "DOWNSIDE"
        modified = replace(label, forward_return=forward, excess_return=forward, realized_class=actual, hit=forward > 0)
        assert dataset([(changed, modified)]).rows()[0]["forecast_target_class"] == target


def test_missing_frozen_band_excluded():
    snap, label = observation()
    payload = snap.payload()
    payload["forecast"]["short_term"].pop("evaluation_contract")
    changed = ReplaySnapshot.freeze(payload)
    data = dataset([(changed, replace(label, snapshot_id=changed.snapshot_id))])
    assert not data.rows() and "FORECAST_TARGET_CONTRACT_UNAVAILABLE" in data.exclusions_json
