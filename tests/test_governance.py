"""Tests for app.evaluation.governance and app.evaluation.governance_cli.

Verifies:
  1. Manual human approval of an evaluated candidate experiment.
  2. Overfit candidate rejection safeguard by default.
  3. Revocation and rollback execution workflow.
  4. Immutable signature and governance hard gates.
  5. Mandatory reviewer identity and rationale requirements.
  6. End-to-end CLI subcommands: approve, reject, revoke, status.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.backtesting.models import canonical, digest
from app.evaluation.governance import (
    GovernanceDecision,
    GovernanceRecord,
    GovernanceRegistry,
    approve_from_report,
    reject_from_report,
    revoke_and_rollback,
)
from app.evaluation.governance_cli import main


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------
def make_mock_report(
    path: Path,
    *,
    exp_id: str = "exp-001",
    outcome: str = "OUT_OF_SAMPLE_IMPROVEMENT",
    recommendation: str = "RECOMMENDED_FOR_MANUAL_REVIEW_AND_PAPER_TESTING",
) -> Path:
    doc = {
        "schema": "stock-intelligence-experiment-evaluation-v1.0",
        "generated_at": "2027-01-01T00:00:00+00:00",
        "evidence_fingerprint": "mock-evidence-fingerprint",
        "evaluation_parameters": {
            "policy_version": "forecast-evaluation-v1.0",
        },
        "evaluated_experiments": [
            {
                "experiment_id": exp_id,
                "hypothesis_id": "hyp-001",
                "title": "Mock Experiment",
                "target_dimension": "calibration",
                "status": "EVALUATED",
                "generalization_outcome": outcome,
                "recommendation": recommendation,
            }
        ],
    }
    path.write_text(canonical(doc), encoding="utf-8")
    return path


# ===========================================================================
# Test 1: Approve from Evaluated Report
# ===========================================================================
def test_approve_from_evaluated_report(tmp_path):
    report_file = make_mock_report(tmp_path / "report.json", exp_id="exp-001")
    reg_dir = tmp_path / "registry"
    registry = GovernanceRegistry(reg_dir)

    record = approve_from_report(
        report_file,
        "exp-001",
        "reviewer.analyst@fund.test",
        "Valid out-of-sample Brier reduction; approved for paper testing.",
        registry,
        rollback_plan="Revert Platt calibrator; restore baseline heuristic priors.",
        timestamp_override="2027-01-01T12:00:00+00:00",
    )

    assert record.decision == GovernanceDecision.APPROVED_FOR_PAPER_TESTING
    assert record.experiment_id == "exp-001"
    assert record.reviewer_id == "reviewer.analyst@fund.test"
    assert record.governance_safeguards["production_authority"] is False
    assert record.governance_safeguards["auto_deploy_permitted"] is False
    assert record.governance_safeguards["bypasses_risk_limits"] is False

    # Check persistence in registry
    assert len(registry.records()) == 1
    assert registry.latest_state("exp-001").decision == GovernanceDecision.APPROVED_FOR_PAPER_TESTING
    assert len(registry.active_approved()) == 1


# ===========================================================================
# Test 2: Overfit Candidate Rejection Safeguard
# ===========================================================================
def test_reject_overfit_candidate_by_default(tmp_path):
    report_file = make_mock_report(
        tmp_path / "report.json",
        exp_id="exp-overfit",
        outcome="OVERFIT_TRAIN_ONLY",
        recommendation="REJECTED_OVERFITS_TRAIN_DEGRADES_OUT_OF_SAMPLE",
    )
    reg_dir = tmp_path / "registry"
    registry = GovernanceRegistry(reg_dir)

    # Attempting to approve an overfit candidate must fail by default
    with pytest.raises(ValueError, match="overfits training"):
        approve_from_report(
            report_file,
            "exp-overfit",
            "reviewer.analyst@fund.test",
            "Should fail",
            registry,
        )

    # With explicit allow_overfit_override flag (e.g. for research-only exploratory runs)
    rec = approve_from_report(
        report_file,
        "exp-overfit",
        "reviewer.analyst@fund.test",
        "Exploratory research run only",
        registry,
        allow_overfit_override=True,
    )
    assert rec.decision == GovernanceDecision.APPROVED_FOR_PAPER_TESTING


# ===========================================================================
# Test 3: Revocation and Rollback Flow
# ===========================================================================
def test_revoke_and_rollback_flow(tmp_path):
    report_file = make_mock_report(tmp_path / "report.json", exp_id="exp-002")
    reg_dir = tmp_path / "registry"
    registry = GovernanceRegistry(reg_dir)

    # 1. Approve
    approve_from_report(
        report_file,
        "exp-002",
        "reviewer.lead@fund.test",
        "Approved for paper testing",
        registry,
    )
    assert len(registry.active_approved()) == 1

    # 2. Revoke and rollback
    rev_rec = revoke_and_rollback(
        "exp-002",
        "risk.officer@fund.test",
        "Degraded performance in shadow testing; rolling back to baseline.",
        registry,
    )
    assert rev_rec.decision == GovernanceDecision.REVOKED_ROLLED_BACK
    assert "EXECUTED_ROLLBACK" in rev_rec.rollback_plan

    # 3. State verification: No longer active
    assert len(registry.active_approved()) == 0
    assert registry.latest_state("exp-002").decision == GovernanceDecision.REVOKED_ROLLED_BACK


# ===========================================================================
# Test 4: Hard Governance Gates Enforced
# ===========================================================================
def test_hard_governance_gates_enforced():
    """Any attempt to authorize production authority or auto-deploy must fail."""
    invalid_safeguards = {
        "production_authority": True,  # FORBIDDEN
        "requires_manual_approval": True,
        "auto_deploy_permitted": False,
        "bypasses_risk_limits": False,
    }
    with pytest.raises(ValueError, match="production authority"):
        GovernanceRecord(
            record_id="test",
            experiment_id="exp",
            hypothesis_id="hyp",
            decision=GovernanceDecision.APPROVED_FOR_PAPER_TESTING,
            reviewer_id="reviewer",
            decision_timestamp="2027-01-01T00:00:00+00:00",
            decision_rationale="test",
            evaluation_report_fingerprint="fp",
            baseline_policy_fingerprint="bfp",
            rollback_plan="plan",
            governance_safeguards=invalid_safeguards,
            record_signature="sig",
        )


# ===========================================================================
# Test 5: Reviewer Identity and Rationale Required
# ===========================================================================
def test_reviewer_identity_and_rationale_required(tmp_path):
    report_file = make_mock_report(tmp_path / "report.json")
    registry = GovernanceRegistry(tmp_path / "registry")

    # Empty reviewer
    with pytest.raises(ValueError, match="Reviewer identity required"):
        approve_from_report(report_file, "exp-001", "", "Valid rationale", registry)

    # Empty rationale
    with pytest.raises(ValueError, match="Explicit decision rationale required"):
        approve_from_report(report_file, "exp-001", "reviewer", "   ", registry)


# ===========================================================================
# Test 6: CLI Workflow (approve -> status -> revoke -> status)
# ===========================================================================
def test_cli_workflow_end_to_end(tmp_path, capsys):
    report_file = make_mock_report(tmp_path / "report.json", exp_id="exp-cli-001")
    reg_dir = tmp_path / "registry"

    # 1. Approve via CLI
    rc_app = main([
        "approve",
        "--report", str(report_file),
        "--experiment-id", "exp-cli-001",
        "--reviewer", "lead.quant@fund.test",
        "--rationale", "Verified OOS Brier score improvement.",
        "--registry-dir", str(reg_dir),
    ])
    assert rc_app == 0

    # 2. Status via CLI
    rc_stat = main(["status", "--registry-dir", str(reg_dir)])
    assert rc_stat == 0
    out = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert out["active_approved_count"] == 1
    assert out["active_approved_experiments"] == ["exp-cli-001"]

    # 3. Revoke via CLI
    rc_rev = main([
        "revoke",
        "--experiment-id", "exp-cli-001",
        "--reviewer", "risk.officer@fund.test",
        "--rationale", "Drawdown limit reached in paper testing.",
        "--registry-dir", str(reg_dir),
    ])
    assert rc_rev == 0

    # 4. Status again via CLI
    rc_stat2 = main(["status", "--registry-dir", str(reg_dir)])
    assert rc_stat2 == 0
    out2 = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert out2["active_approved_count"] == 0
