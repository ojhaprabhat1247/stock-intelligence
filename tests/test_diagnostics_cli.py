"""Tests for app.evaluation.diagnostics_cli.

All test data is synthetic fixture data produced by the observation() helper
from test_forecast_evaluation_calibration.py. No real broker API calls are made.
No real archived market data is used; results must not be interpreted as evidence
of real predictive quality.

Test coverage:
  1. end_to_end_integration       -- valid run → 3 JSON files produced, schema keys present
  2. determinism                  -- identical argv → identical file contents byte-for-byte
  3. governance_intact            -- candidate_experiments governance fields are always hard-coded safe
  4. insufficient_sample_labeling -- fewer rows than min_samples → sample_state=INSUFFICIENT
  5. missing_mfe_handled_safely   -- rows with mfe/mae=None → no crash; early_exits is empty
  6. separates_facts_from_hypotheses -- verified_facts: verified=true; hypotheses: verified=false, status=HYPOTHESIS_ONLY
  7. horizon_filter               -- --horizon restricts rows to that horizon only
  8. output_inside_run_dir_refused -- --output-dir inside run_dir raises SystemExit
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from app.backtesting.models import (
    ForwardOutcome,
    ReplaySnapshot,
    canonical,
    digest,
)
from app.backtesting.policy import LABEL_POLICY
from app.evaluation.diagnostics_cli import main


# ---------------------------------------------------------------------------
# Constants shared with test_forecast_evaluation_calibration.py
# ---------------------------------------------------------------------------
AT = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
AS_OF = datetime(2027, 1, 1, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Monkeypatch calendar (required by build_dataset → session_bounds)
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr("app.technical_v2.bars.is_trading_day", lambda d, e: d.weekday() < 5)
    monkeypatch.setattr("app.technical_v2.bars.get_special_session", lambda d, e: None)
    monkeypatch.setattr("app.backtesting.labels.is_trading_day", lambda d, e: d.weekday() < 5)


# ---------------------------------------------------------------------------
# Fixture helpers (identical semantics to test_forecast_evaluation_calibration.py)
# ---------------------------------------------------------------------------

def observation(
    index=0,
    *,
    at=AT,
    probability=0.7,
    actual="UPSIDE",
    horizon="short_term",
    sector=None,
    mfe_override=None,
    mae_override=None,
    excess_return_override=None,
):
    """Build a synthetic (ReplaySnapshot, ForwardOutcome) pair for testing."""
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

    # Build forward horizon end date (walk forward from AT over trading days)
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
    excess = excess_return_override if excess_return_override is not None else forward - benchmark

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
        mfe=mfe_override,
        mae=mae_override,
    )
    return snap, label


def write_run(path: Path, observations=()) -> dict:
    """Write a minimal COMPLETED replay run directory. Returns the manifest."""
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


# ---------------------------------------------------------------------------
# Helper to build a representative set of observations
# ---------------------------------------------------------------------------

def _make_observations(n: int = 30, *, horizon: str = "short_term"):
    """Build n synthetic observations with mixed upside/downside outcomes."""
    obs = []
    for i in range(n):
        # Alternate: first half high probability & wrong (failures), second half low prob & right (missed)
        if i < n // 2:
            obs.append(observation(i, probability=0.75, actual="DOWNSIDE", horizon=horizon))
        else:
            obs.append(observation(i, probability=0.3, actual="UPSIDE", horizon=horizon))
    return obs


# ===========================================================================
# Test 1: End-to-end integration
# ===========================================================================

def test_end_to_end_integration(tmp_path):
    """Valid completed run → three JSON artifact files with expected schema keys."""
    run_dir = tmp_path / "run"
    out_dir = tmp_path / "out"
    obs = _make_observations(30)
    write_run(run_dir, obs)

    rc = main([
        "--run-directory", str(run_dir),
        "--output-dir", str(out_dir),
        "--generated-at", AS_OF.isoformat(),
        "--horizon", "short_term",
    ])
    assert rc == 0

    # All three artifact files must exist
    diag_path = out_dir / "diagnostics.json"
    hyp_path = out_dir / "hypotheses.json"
    exp_path = out_dir / "candidate_experiments.json"
    for p in (diag_path, hyp_path, exp_path):
        assert p.exists(), f"Expected output file missing: {p}"

    # diagnostics.json schema keys
    diag = json.loads(diag_path.read_text())
    for key in (
        "schema", "generated_at", "run_metadata", "analysis_parameters",
        "data_provenance", "sample_state", "analysis_status", "summary",
        "failed_predictions", "missed_winners", "early_exits",
        "calibration_gaps", "failure_patterns",
    ):
        assert key in diag, f"Missing key in diagnostics.json: {key}"

    assert diag["schema"] == "stock-intelligence-diagnostics-v1.0"
    assert diag["run_metadata"]["manifest_status"] == "COMPLETED"
    assert diag["analysis_parameters"]["horizon_filter"] == "short_term"

    # hypotheses.json schema keys
    hyp = json.loads(hyp_path.read_text())
    for key in ("schema", "generated_at", "evidence_fingerprint",
                 "epistemic_boundary", "verified_facts", "hypotheses"):
        assert key in hyp, f"Missing key in hypotheses.json: {key}"
    assert hyp["schema"] == "stock-intelligence-hypotheses-v1.0"

    # candidate_experiments.json schema keys
    exp = json.loads(exp_path.read_text())
    for key in ("schema", "generated_at", "evidence_fingerprint",
                 "governance_summary", "candidate_experiments"):
        assert key in exp, f"Missing key in candidate_experiments.json: {key}"
    assert exp["schema"] == "stock-intelligence-experiments-v1.0"


# ===========================================================================
# Test 2: Determinism — identical argv → identical bytes
# ===========================================================================

def test_deterministic_output(tmp_path):
    """Two runs with identical argv must produce byte-identical output files."""
    run_dir = tmp_path / "run"
    obs = _make_observations(20)
    write_run(run_dir, obs)

    out1 = tmp_path / "out1"
    out2 = tmp_path / "out2"

    argv = [
        "--run-directory", str(run_dir),
        "--generated-at", AS_OF.isoformat(),
        "--horizon", "short_term",
    ]

    assert main(argv + ["--output-dir", str(out1)]) == 0
    assert main(argv + ["--output-dir", str(out2)]) == 0

    for name in ("diagnostics.json", "hypotheses.json", "candidate_experiments.json"):
        content1 = (out1 / name).read_bytes()
        content2 = (out2 / name).read_bytes()
        assert content1 == content2, f"Non-deterministic output for {name}"

    # experiment IDs must be content-addressed (same content → same ID)
    exp1 = json.loads((out1 / "candidate_experiments.json").read_text())
    exp2 = json.loads((out2 / "candidate_experiments.json").read_text())
    ids1 = {e["experiment_id"] for e in exp1["candidate_experiments"]}
    ids2 = {e["experiment_id"] for e in exp2["candidate_experiments"]}
    assert ids1 == ids2, "Experiment IDs must be deterministic across runs"


# ===========================================================================
# Test 3: Governance hard gates
# ===========================================================================

def test_governance_intact(tmp_path):
    """candidate_experiments.json must always have hard-coded governance gates."""
    run_dir = tmp_path / "run"
    out_dir = tmp_path / "out"
    obs = _make_observations(25)
    write_run(run_dir, obs)

    assert main([
        "--run-directory", str(run_dir),
        "--output-dir", str(out_dir),
        "--generated-at", AS_OF.isoformat(),
        "--horizon", "short_term",
    ]) == 0

    exp_doc = json.loads((out_dir / "candidate_experiments.json").read_text())
    gov = exp_doc["governance_summary"]

    assert gov["production_authority"] is False, "production_authority must be False"
    assert gov["requires_manual_approval"] is True, "requires_manual_approval must be True"
    assert gov["auto_deploy_permitted"] is False, "auto_deploy_permitted must be False"
    assert gov["bypasses_risk_limits"] is False, "bypasses_risk_limits must be False"
    assert gov["approval_status"] == "PENDING_MANUAL_REVIEW"

    # Each individual experiment must also carry governance fields
    for exp in exp_doc["candidate_experiments"]:
        gov_e = exp.get("governance", {})
        assert gov_e.get("production_authority") is False
        assert gov_e.get("requires_manual_approval") is True
        assert gov_e.get("auto_deploy_permitted") is False
        assert gov_e.get("bypasses_risk_limits") is False


# ===========================================================================
# Test 4: Insufficient-sample labelling
# ===========================================================================

def test_insufficient_sample_labeling(tmp_path):
    """When rows < min_samples, diagnostics.json sample_state must be INSUFFICIENT."""
    run_dir = tmp_path / "run"
    out_dir = tmp_path / "out"
    # Only 3 observations, well below default min_samples=100
    obs = _make_observations(3)
    write_run(run_dir, obs)

    assert main([
        "--run-directory", str(run_dir),
        "--output-dir", str(out_dir),
        "--generated-at", AS_OF.isoformat(),
        "--horizon", "short_term",
        "--min-samples", "100",
    ]) == 0

    diag = json.loads((out_dir / "diagnostics.json").read_text())
    assert diag["sample_state"] == "INSUFFICIENT", (
        f"Expected INSUFFICIENT for 3 samples, got {diag['sample_state']!r}"
    )
    # Summary counts must still be present (just with INSUFFICIENT label)
    assert "summary" in diag
    assert diag["summary"]["sample_count"] == 3


# ===========================================================================
# Test 5: Missing mfe/mae handled safely — no crash, early_exits is empty
# ===========================================================================

def test_missing_mfe_handled_safely(tmp_path):
    """Rows with mfe=None / mae=None must not crash; early_exits must be empty."""
    run_dir = tmp_path / "run"
    out_dir = tmp_path / "out"
    # Force mfe=None and mae=None on all observations
    obs = [
        observation(i, probability=0.75, actual="DOWNSIDE", mfe_override=None, mae_override=None)
        for i in range(10)
    ]
    write_run(run_dir, obs)

    assert main([
        "--run-directory", str(run_dir),
        "--output-dir", str(out_dir),
        "--generated-at", AS_OF.isoformat(),
        "--horizon", "short_term",
    ]) == 0

    diag = json.loads((out_dir / "diagnostics.json").read_text())
    assert diag["early_exits"] == [], (
        "early_exits must be empty when mfe/mae are None"
    )
    assert diag["summary"]["early_exit_count"] == 0


# ===========================================================================
# Test 6: Epistemic separation — verified_facts vs hypotheses
# ===========================================================================

def test_separates_facts_from_hypotheses(tmp_path):
    """verified_facts must all have verified=true; hypotheses verified=false, status=HYPOTHESIS_ONLY."""
    run_dir = tmp_path / "run"
    out_dir = tmp_path / "out"
    obs = _make_observations(30)
    write_run(run_dir, obs)

    assert main([
        "--run-directory", str(run_dir),
        "--output-dir", str(out_dir),
        "--generated-at", AS_OF.isoformat(),
        "--horizon", "short_term",
    ]) == 0

    hyp_doc = json.loads((out_dir / "hypotheses.json").read_text())

    # Epistemic boundary claims must be present
    boundary = hyp_doc["epistemic_boundary"]
    assert boundary["verified_facts_are_immutable"] is True
    assert boundary["hypotheses_require_out_of_sample_validation"] is True
    assert boundary["hypotheses_must_not_auto_deploy"] is True

    # All verified_facts must have verified=true
    for fact in hyp_doc["verified_facts"]:
        assert fact["verified"] is True, (
            f"VerifiedFact {fact.get('fact_id')} has verified={fact.get('verified')!r}"
        )
        assert fact["immutable"] is True

    # All hypotheses must have verified=false and status=HYPOTHESIS_ONLY
    for hyp in hyp_doc["hypotheses"]:
        assert hyp["verified"] is False, (
            f"Hypothesis {hyp.get('hypothesis_id')} has verified={hyp.get('verified')!r}"
        )
        assert hyp["status"] == "HYPOTHESIS_ONLY", (
            f"Hypothesis status must be HYPOTHESIS_ONLY, got {hyp.get('status')!r}"
        )


# ===========================================================================
# Test 7: Horizon filter restricts rows to the specified horizon
# ===========================================================================

def test_horizon_filter_restricts_rows(tmp_path):
    """--horizon=short_term must exclude medium_term rows; analysis only uses correct horizon."""
    run_dir = tmp_path / "run"
    out_dir_all = tmp_path / "out_all"
    out_dir_filtered = tmp_path / "out_filtered"

    # Mix of short_term and medium_term observations
    short_obs = _make_observations(10, horizon="short_term")
    medium_obs = _make_observations(5, horizon="medium_term")
    # Re-index medium to avoid duplicate S0..S9
    medium_obs = [
        observation(100 + i, probability=0.3, actual="UPSIDE", horizon="medium_term")
        for i in range(5)
    ]
    all_obs = short_obs + medium_obs
    write_run(run_dir, all_obs)

    # Without filter
    assert main([
        "--run-directory", str(run_dir),
        "--output-dir", str(out_dir_all),
        "--generated-at", AS_OF.isoformat(),
    ]) == 0

    # With short_term filter
    assert main([
        "--run-directory", str(run_dir),
        "--output-dir", str(out_dir_filtered),
        "--generated-at", AS_OF.isoformat(),
        "--horizon", "short_term",
    ]) == 0

    diag_all = json.loads((out_dir_all / "diagnostics.json").read_text())
    diag_filtered = json.loads((out_dir_filtered / "diagnostics.json").read_text())

    # The filtered analysis must cover fewer or equal rows
    assert diag_filtered["summary"]["sample_count"] <= diag_all["summary"]["sample_count"]

    # The horizons_analysed list for filtered must only contain short_term
    horizons_analysed = diag_filtered["data_provenance"]["horizons_analysed"]
    assert horizons_analysed == ["short_term"] or horizons_analysed == [], (
        f"Unexpected horizons: {horizons_analysed}"
    )


# ===========================================================================
# Test 8: Output dir inside run dir is refused
# ===========================================================================

def test_output_inside_run_dir_refused(tmp_path):
    """--output-dir that is inside --run-directory must cause SystemExit."""
    run_dir = tmp_path / "run"
    obs = _make_observations(5)
    write_run(run_dir, obs)

    # Output dir set to a subdirectory of the run dir
    nested_out = run_dir / "diagnostics_output"

    with pytest.raises(SystemExit):
        main([
            "--run-directory", str(run_dir),
            "--output-dir", str(nested_out),
            "--generated-at", AS_OF.isoformat(),
        ])

    # Output dir set to the run dir itself
    with pytest.raises(SystemExit):
        main([
            "--run-directory", str(run_dir),
            "--output-dir", str(run_dir),
            "--generated-at", AS_OF.isoformat(),
        ])
