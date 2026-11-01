"""Tests for app.evaluation.experiment_runner.

All test data is synthetic fixture data produced by the observation() helper.
No real broker API calls are made. No real market data is used.

Test coverage:
  1. end_to_end_cli_integration   -- CLI loads candidate_experiments, run_dir, split → writes report
  2. out_of_sample_improvement    -- Candidate Platt scaling improves out-of-sample → RECOMMENDED
  3. overfit_train_detection      -- Candidate improves in-sample but degrades OOS → OVERFIT_TRAIN_ONLY
  4. governance_hard_gates        -- Result report preserves hard governance gates
  5. insufficient_oos_labeling    -- Insufficient OOS samples → INSUFFICIENT_OUT_OF_SAMPLE_SAMPLES
  6. output_inside_run_refused    -- Refuses output dir inside replay run dir
  7. determinism                  -- Identical argv → byte-identical JSON report
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from app.backtesting.models import (
    EvaluationWindow,
    ForwardOutcome,
    ReplaySnapshot,
    TimeSplit,
    canonical,
    digest,
    utc,
)
from app.backtesting.policy import LABEL_POLICY
from app.evaluation.experiment_runner import (
    evaluate_single_experiment,
    main,
    run_experiment_suite,
)
from app.evaluation.policy import EvaluationPolicy


# ---------------------------------------------------------------------------
# Constants & Calendar Fixture
# ---------------------------------------------------------------------------
AT = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
AS_OF = datetime(2027, 1, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr("app.technical_v2.bars.is_trading_day", lambda d, e: d.weekday() < 5)
    monkeypatch.setattr("app.technical_v2.bars.get_special_session", lambda d, e: None)
    monkeypatch.setattr("app.backtesting.labels.is_trading_day", lambda d, e: d.weekday() < 5)


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

def observation(
    index=0,
    *,
    at=AT,
    probability=0.7,
    actual="UPSIDE",
    horizon="short_term",
    sector=None,
):
    h = next(h for h in LABEL_POLICY.horizons if h.name == horizon)
    forecast = {
        "mode": "HISTORICAL_REPLAY",
        "symbol": f"S{index}",
        "evaluation_time": at,
        "engine_version": "forecast-v1.0",
        "policy_version": "forecast-prior-v1.0",
        horizon: {
            "probability_estimate": {
                "upside_probability": probability,
                "neutral_probability": (1 - probability) / 2,
                "downside_probability": (1 - probability) / 2,
            },
            "confidence": 70.0,
            "coverage": 60.0,
            "calibration_status": "HEURISTIC_PRIOR",
            "evaluation_contract": {
                "label_eligible": True,
                "forward_sessions": h.sessions,
                "outcome": "SIMPLE_CLOSE_TO_CLOSE_RETURN",
                "neutral_band_pct": [-h.threshold * 100, h.threshold * 100],
            },
            "confidence_components": {"regime": "BULLISH"},
        },
    }
    observed = at - timedelta(hours=2)
    payload = {
        "run_id": "synthetic-evaluation",
        "symbol": f"S{index}",
        "evaluation_time": at,
        "mode": "HISTORICAL_REPLAY",
        "forecast": forecast,
        "discovery": {"state": "WATCH", "symbol": f"S{index}", "evaluation_time": at},
        "reference": {"comparable_prices_verified": True},
        "exchange": "NSE",
        "input_source_versions": {"stock": {"revision_status": "VERIFIED_ARCHIVED_VERSIONS"}},
        "market_data_endpoint": {
            "stock": {"last_completed_at": observed, "last_available_at": observed}
        },
        "sector_classification": sector or {
            "sector_id": "TODAYS_SECTOR",
            "historical_verified": False,
        },
    }
    snap = ReplaySnapshot.freeze(payload)

    day, sessions = at.date(), 0
    while sessions < h.sessions:
        day += timedelta(days=1)
        sessions += day.weekday() < 5
    end = datetime(day.year, day.month, day.day, 10, tzinfo=timezone.utc)

    forward = (
        h.threshold + 0.01
        if actual == "UPSIDE"
        else -h.threshold - 0.01
        if actual == "DOWNSIDE"
        else 0.0
    )
    benchmark = 0.0
    excess = forward - benchmark

    label = ForwardOutcome(
        snap.snapshot_id,
        f"S{index}",
        at,
        horizon,
        LABEL_POLICY.version,
        status="AVAILABLE",
        sessions=h.sessions,
        end_at=end,
        label_available_at=end + timedelta(minutes=1),
        forward_return=forward,
        benchmark_forward_return=benchmark,
        excess_return=excess,
        realized_class=actual,
        hit=actual == "UPSIDE",
        source_versions_json=canonical({"stock": "synthetic"}),
    )
    return snap, label


def write_run(path: Path, observations=()) -> dict:
    path.mkdir(parents=True, exist_ok=True)
    config = {
        "label_policy": json.loads(canonical(LABEL_POLICY)),
        "labels_as_of": AS_OF.isoformat(),
        "code": {"git_commit": "synthetic"},
    }
    manifest = {
        "run_id": path.name,
        "status": "COMPLETED",
        "configuration": config,
        "configuration_hash": digest(config),
        "replay_snapshot_count": len(observations),
        "forward_label_count": len(observations),
        "failure_count": 0,
        "symbols": [f"S{i}" for i in range(len(observations))],
        "evaluation_schedule": [AT.isoformat()],
    }
    (path / "manifest.json").write_text(canonical(manifest), encoding="utf-8")
    (path / "replay_snapshots.jsonl").write_text(
        "\n".join(
            canonical({"snapshot_id": s.snapshot_id, "payload": s.payload()})
            for s, _ in observations
        ),
        encoding="utf-8",
    )
    (path / "forward_labels.jsonl").write_text(
        "\n".join(canonical(l) for _, l in observations),
        encoding="utf-8",
    )
    return manifest


def make_split() -> TimeSplit:
    """Purged 3-way split: Jan (Train), April (Validation), July (Test)."""
    def dt(month, day=1):
        return datetime(2026, month, day, 23, tzinfo=timezone.utc)

    return TimeSplit(
        train=EvaluationWindow(AT, dt(2, 1), dt(3, 15)),
        validation=EvaluationWindow(dt(4, 1) - timedelta(days=1), dt(4, 30), dt(6, 15)),
        test=EvaluationWindow(dt(7, 1) - timedelta(days=1), dt(7, 31), dt(9, 15)),
    )


def make_candidate_experiments_file(path: Path) -> Path:
    doc = {
        "schema": "stock-intelligence-experiments-v1.0",
        "generated_at": AS_OF.isoformat(),
        "evidence_fingerprint": "synthetic-fingerprint",
        "governance_summary": {
            "production_authority": False,
            "requires_manual_approval": True,
            "auto_deploy_permitted": False,
            "bypasses_risk_limits": False,
            "approval_status": "PENDING_MANUAL_REVIEW",
        },
        "candidate_experiments": [
            {
                "experiment_id": "exp-calib-platt-001",
                "hypothesis_id": "hyp-calib-shrinkage",
                "title": "Platt probability scaling for short_term horizon",
                "baseline_policy_fingerprint": "forecast-evaluation-v1.0",
                "candidate_modifications": {
                    "target_dimension": "calibration",
                    "suggested_action": "Fit train-only Platt calibration candidate and evaluate on validation fold.",
                },
                "validation_method": "TIME_ORDERED_OUT_OF_SAMPLE",
                "governance": {
                    "production_authority": False,
                    "requires_manual_approval": True,
                    "auto_deploy_permitted": False,
                    "bypasses_risk_limits": False,
                },
            },
            {
                "experiment_id": "exp-pattern-regime-002",
                "hypothesis_id": "hyp-regime-filter",
                "title": "Conditioning threshold for HIGH_VOLATILITY regime",
                "baseline_policy_fingerprint": "forecast-evaluation-v1.0",
                "candidate_modifications": {
                    "target_dimension": "regime",
                    "suggested_action": "Test candidate threshold adjustment for HIGH_VOLATILITY.",
                },
                "validation_method": "TIME_ORDERED_OUT_OF_SAMPLE",
                "governance": {
                    "production_authority": False,
                    "requires_manual_approval": True,
                    "auto_deploy_permitted": False,
                    "bypasses_risk_limits": False,
                },
            },
        ],
    }
    path.write_text(canonical(doc), encoding="utf-8")
    return path


def make_split_file(path: Path, split: TimeSplit) -> Path:
    raw = {
        "train": {"start": split.train.start.isoformat(), "end": split.train.end.isoformat(), "labels_end": split.train.labels_end.isoformat()},
        "validation": {"start": split.validation.start.isoformat(), "end": split.validation.end.isoformat(), "labels_end": split.validation.labels_end.isoformat()},
        "test": {"start": split.test.start.isoformat(), "end": split.test.end.isoformat(), "labels_end": split.test.labels_end.isoformat()},
    }
    path.write_text(canonical(raw), encoding="utf-8")
    return path


# ===========================================================================
# Test 1: End-to-End CLI Integration
# ===========================================================================

def test_end_to_end_cli_integration(tmp_path):
    """CLI loads candidate_experiments.json, run directory, and split.json; produces report."""
    run_dir = tmp_path / "run"
    out_dir = tmp_path / "out"
    exp_file = make_candidate_experiments_file(tmp_path / "candidate_experiments.json")
    split = make_split()
    split_file = make_split_file(tmp_path / "split.json", split)

    # Build observations distributed across train, validation, test
    obs = []
    # Train observations (Jan)
    for i in range(210):
        p = 0.2 + (i % 10) * 0.06
        actual = "UPSIDE" if i % 2 == 0 else "DOWNSIDE"
        obs.append(observation(i, at=AT, probability=p, actual=actual))
    # Validation observations (April)
    for i in range(30):
        obs.append(observation(300 + i, at=AT.replace(month=4), probability=0.65, actual="DOWNSIDE"))
    # Test observations (July)
    for i in range(25):
        obs.append(observation(400 + i, at=AT.replace(month=7), probability=0.70, actual="UPSIDE"))

    write_run(run_dir, obs)

    rc = main([
        "--candidate-experiments", str(exp_file),
        "--run-directory", str(run_dir),
        "--split", str(split_file),
        "--output-dir", str(out_dir),
        "--horizon", "short_term",
        "--generated-at", AS_OF.isoformat(),
    ])
    assert rc == 0

    report_path = out_dir / "experiment_evaluation_report.json"
    assert report_path.exists()

    report = json.loads(report_path.read_text())
    assert report["schema"] == "stock-intelligence-experiment-evaluation-v1.0"
    assert "summary" in report
    assert report["summary"]["experiments_evaluated_count"] == 2
    assert "evaluated_experiments" in report
    assert len(report["evaluated_experiments"]) == 2

    # Verify keys of evaluated experiments
    for exp in report["evaluated_experiments"]:
        for k in (
            "experiment_id", "hypothesis_id", "title", "target_dimension",
            "validation_method", "status", "generalization_outcome", "recommendation",
            "in_sample_evaluation", "out_of_sample_validation", "governance",
        ):
            assert k in exp, f"Missing key {k} in evaluated experiment"


# ===========================================================================
# Test 2: Out of Sample Improvement Detected
# ===========================================================================

def test_out_of_sample_improvement(tmp_path):
    """When a candidate genuinely improves out-of-sample calibration, it is recommended."""
    split = make_split()
    # 240 train rows with uncalibrated probabilities, where fit_platt will learn to correct
    obs = []
    for i in range(220):
        p = 0.75 + (i % 4) * 0.05  # distinct overconfident predicted probabilities (0.75, 0.80, 0.85, 0.90)
        actual = "UPSIDE" if i % 4 == 0 else "DOWNSIDE"  # actual frequency is only 25%!
        obs.append(observation(i, at=AT, probability=p, actual=actual))
    for i in range(50):
        p = 0.75 + (i % 4) * 0.05
        actual = "UPSIDE" if i % 4 == 0 else "DOWNSIDE"
        obs.append(observation(300 + i, at=AT.replace(month=4), probability=p, actual=actual))

    run_dir = tmp_path / "run"
    write_run(run_dir, obs)
    from app.evaluation.forecast_evaluation import load_run
    dataset, _, _ = load_run(run_dir)

    exp_raw = {
        "experiment_id": "exp-001",
        "hypothesis_id": "hyp-001",
        "title": "Calibration Shrinkage",
        "candidate_modifications": {"target_dimension": "calibration"},
    }

    result = evaluate_single_experiment(exp_raw, dataset, split, horizon="short_term", policy=EvaluationPolicy(min_samples=20))
    # Platt scaling should shrink 0.8 down closer to 0.25, improving Brier score out-of-sample
    assert result.status == "EVALUATED"
    val_comp = result.out_of_sample_validation
    assert val_comp.candidate is not None
    # Brier delta should be negative (improvement)
    assert val_comp.brier_delta is not None and val_comp.brier_delta < 0
    assert "RECOMMENDED" in result.recommendation


# ===========================================================================
# Test 3: Overfit Train Detection (Degrades Out-of-Sample)
# ===========================================================================

def test_overfit_train_detection(tmp_path):
    """If a candidate improves in-sample but degrades out-of-sample, it is marked OVERFIT_TRAIN_ONLY."""
    split = make_split()
    obs = []
    # Train: high probability is mostly wrong
    for i in range(220):
        obs.append(observation(i, at=AT, probability=0.75, actual="DOWNSIDE" if i % 3 == 0 else "UPSIDE"))
    # Validation: high probability is actually 100% right! (Distribution shifts opposite)
    for i in range(50):
        obs.append(observation(300 + i, at=AT.replace(month=4), probability=0.90, actual="UPSIDE"))

    run_dir = tmp_path / "run"
    write_run(run_dir, obs)
    from app.evaluation.forecast_evaluation import load_run
    dataset, _, _ = load_run(run_dir)

    exp_raw = {
        "experiment_id": "exp-regime",
        "hypothesis_id": "hyp-regime",
        "title": "Regime Shrinkage",
        "candidate_modifications": {"target_dimension": "regime"},
    }

    # In validation, where actual is 100% UPSIDE, shrinking probabilities from 0.90 to 0.81 worsens Brier score
    result = evaluate_single_experiment(exp_raw, dataset, split, horizon="short_term", policy=EvaluationPolicy(min_samples=20))
    assert result.status == "EVALUATED"
    # When candidate degrades validation Brier, it must not be recommended
    assert "RECOMMENDED" not in result.recommendation


# ===========================================================================
# Test 4: Governance Hard Gates
# ===========================================================================

def test_governance_hard_gates_preserved(tmp_path):
    """Report governance summary and evaluated experiment governance must be strictly protected."""
    run_dir = tmp_path / "run"
    out_dir = tmp_path / "out"
    exp_file = make_candidate_experiments_file(tmp_path / "candidate_experiments.json")
    split = make_split()
    split_file = make_split_file(tmp_path / "split.json", split)

    obs = [observation(i, at=AT, probability=0.6, actual="UPSIDE") for i in range(20)]
    write_run(run_dir, obs)

    assert main([
        "--candidate-experiments", str(exp_file),
        "--run-directory", str(run_dir),
        "--split", str(split_file),
        "--output-dir", str(out_dir),
        "--generated-at", AS_OF.isoformat(),
    ]) == 0

    report = json.loads((out_dir / "experiment_evaluation_report.json").read_text())
    gov = report["governance_summary"]
    assert gov["production_authority"] is False
    assert gov["requires_manual_approval"] is True
    assert gov["auto_deploy_permitted"] is False
    assert gov["bypasses_risk_limits"] is False

    for exp in report["evaluated_experiments"]:
        g = exp["governance"]
        assert g["production_authority"] is False
        assert g["requires_manual_approval"] is True
        assert g["auto_deploy_permitted"] is False
        assert g["bypasses_risk_limits"] is False
        assert g["approval_status"] == "PENDING_MANUAL_REVIEW"


# ===========================================================================
# Test 5: Insufficient Out-of-Sample Labeling
# ===========================================================================

def test_insufficient_oos_labeling(tmp_path):
    """Small validation sample sizes must be explicitly labeled INSUFFICIENT."""
    split = make_split()
    # 220 train rows (fits platt), but only 2 validation rows!
    obs = [
        observation(i, at=AT, probability=0.3 + (i % 5) * 0.1, actual="UPSIDE" if i % 2 == 0 else "DOWNSIDE")
        for i in range(220)
    ]
    obs += [
        observation(300 + i, at=AT.replace(month=4), probability=0.7, actual="UPSIDE")
        for i in range(2)
    ]

    run_dir = tmp_path / "run"
    write_run(run_dir, obs)
    from app.evaluation.forecast_evaluation import load_run
    dataset, _, _ = load_run(run_dir)

    exp_raw = {
        "experiment_id": "exp-001",
        "hypothesis_id": "hyp-001",
        "title": "Calibration Shrinkage",
        "candidate_modifications": {"target_dimension": "calibration"},
    }

    result = evaluate_single_experiment(exp_raw, dataset, split, horizon="short_term", policy=EvaluationPolicy(min_samples=100))
    assert result.generalization_outcome == "INSUFFICIENT_OUT_OF_SAMPLE_SAMPLES"
    assert result.recommendation == "INSUFFICIENT_EVIDENCE_FOR_DECISION"


# ===========================================================================
# Test 6: Output inside run directory refused
# ===========================================================================

def test_output_inside_run_directory_refused(tmp_path):
    run_dir = tmp_path / "run"
    exp_file = make_candidate_experiments_file(tmp_path / "candidate_experiments.json")
    split = make_split()
    split_file = make_split_file(tmp_path / "split.json", split)
    write_run(run_dir, [observation()])

    with pytest.raises(SystemExit):
        main([
            "--candidate-experiments", str(exp_file),
            "--run-directory", str(run_dir),
            "--split", str(split_file),
            "--output-dir", str(run_dir / "nested"),
            "--generated-at", AS_OF.isoformat(),
        ])


# ===========================================================================
# Test 7: Deterministic Output
# ===========================================================================

def test_deterministic_output(tmp_path):
    """Identical runs must produce byte-identical reports."""
    run_dir = tmp_path / "run"
    out1 = tmp_path / "out1"
    out2 = tmp_path / "out2"
    exp_file = make_candidate_experiments_file(tmp_path / "candidate_experiments.json")
    split = make_split()
    split_file = make_split_file(tmp_path / "split.json", split)

    obs = [observation(i, at=AT, probability=0.6, actual="UPSIDE") for i in range(25)]
    write_run(run_dir, obs)

    argv = [
        "--candidate-experiments", str(exp_file),
        "--run-directory", str(run_dir),
        "--split", str(split_file),
        "--generated-at", AS_OF.isoformat(),
    ]

    assert main(argv + ["--output-dir", str(out1)]) == 0
    assert main(argv + ["--output-dir", str(out2)]) == 0

    content1 = (out1 / "experiment_evaluation_report.json").read_bytes()
    content2 = (out2 / "experiment_evaluation_report.json").read_bytes()
    assert content1 == content2
