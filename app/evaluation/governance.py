"""Experiment Governance, Manual Approval, and Rollback Registry.

Strict Human-in-the-Loop Governance:
- Candidate experiments can NEVER auto-deploy or acquire production authority.
- Every candidate change requires explicit manual human approval by an identifiable reviewer.
- Every approval record is content-addressed, cryptographic, and append-only.
- Every approved experiment includes an explicit, immutable rollback contract specifying
  the exact baseline policy hash and configuration to restore.
- Zero production strategy mutations: production weights, risk limits, and model code
  are never modified.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from app.backtesting.models import canonical, digest, utc
from .learning import ExperimentGovernance


# ---------------------------------------------------------------------------
# Governance Decision States
# ---------------------------------------------------------------------------
class GovernanceDecision:
    APPROVED_FOR_PAPER_TESTING = "APPROVED_FOR_PAPER_TESTING"
    REJECTED = "REJECTED"
    REVOKED_ROLLED_BACK = "REVOKED_ROLLED_BACK"


ALLOWED_DECISIONS = {
    GovernanceDecision.APPROVED_FOR_PAPER_TESTING,
    GovernanceDecision.REJECTED,
    GovernanceDecision.REVOKED_ROLLED_BACK,
}


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class GovernanceRecord:
    record_id: str
    experiment_id: str
    hypothesis_id: str
    decision: str
    reviewer_id: str
    decision_timestamp: str
    decision_rationale: str
    evaluation_report_fingerprint: str
    baseline_policy_fingerprint: str
    rollback_plan: str
    governance_safeguards: dict[str, bool]
    record_signature: str

    def __post_init__(self):
        if self.decision not in ALLOWED_DECISIONS:
            raise ValueError(f"Invalid governance decision: {self.decision}")
        if not self.reviewer_id or not self.reviewer_id.strip():
            raise ValueError("Reviewer identity required for manual approval")
        if not self.decision_rationale or not self.decision_rationale.strip():
            raise ValueError("Explicit decision rationale required")
        if self.governance_safeguards.get("production_authority") is not False:
            raise ValueError("Approved experiments must never have production authority")
        if self.governance_safeguards.get("bypasses_risk_limits") is not False:
            raise ValueError("Approved experiments must never bypass risk limits")
        if self.governance_safeguards.get("auto_deploy_permitted") is not False:
            raise ValueError("Auto-deploy is strictly forbidden")


# ---------------------------------------------------------------------------
# Governance Registry Ledger
# ---------------------------------------------------------------------------
class GovernanceRegistry:
    """Append-only, checksummed ledger of human governance decisions."""

    def __init__(self, registry_dir: Path | str):
        self.directory = Path(registry_dir).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.ledger_file = self.directory / "governance_registry.jsonl"

    def records(self) -> list[GovernanceRecord]:
        """Read all governance records in chronological order."""
        if not self.ledger_file.exists():
            return []
        records = []
        for line in self.ledger_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            records.append(GovernanceRecord(**item))
        return records

    def latest_state(self, experiment_id: str) -> GovernanceRecord | None:
        """Get the latest decision record for a specific experiment."""
        matching = [r for r in self.records() if r.experiment_id == experiment_id]
        return matching[-1] if matching else None

    def active_approved(self) -> list[GovernanceRecord]:
        """Return all currently approved (and not subsequently revoked/rejected) experiments."""
        states: dict[str, GovernanceRecord] = {}
        for r in self.records():
            states[r.experiment_id] = r
        return [
            r for r in states.values()
            if r.decision == GovernanceDecision.APPROVED_FOR_PAPER_TESTING
        ]

    def _append_record(self, record: GovernanceRecord) -> None:
        line = canonical(asdict(record)) + "\n"
        with self.ledger_file.open("a", encoding="utf-8", newline="\n") as f:
            f.write(line)

    def record_decision(
        self,
        *,
        experiment_id: str,
        hypothesis_id: str,
        decision: str,
        reviewer_id: str,
        decision_rationale: str,
        evaluation_report_fingerprint: str,
        baseline_policy_fingerprint: str,
        rollback_plan: str,
        timestamp_override: str | None = None,
    ) -> GovernanceRecord:
        """Issue an immutable, cryptographic governance decision."""
        ts = timestamp_override or datetime.now(timezone.utc).isoformat()

        safeguards = {
            "production_authority": False,
            "requires_manual_approval": True,
            "auto_deploy_permitted": False,
            "bypasses_risk_limits": False,
            "requires_shadow_testing_before_production": True,
        }

        payload = {
            "experiment_id": experiment_id,
            "hypothesis_id": hypothesis_id,
            "decision": decision,
            "reviewer_id": reviewer_id.strip(),
            "decision_timestamp": ts,
            "decision_rationale": decision_rationale.strip(),
            "evaluation_report_fingerprint": evaluation_report_fingerprint,
            "baseline_policy_fingerprint": baseline_policy_fingerprint,
            "rollback_plan": rollback_plan.strip(),
            "governance_safeguards": safeguards,
        }

        signature = digest(payload)
        record_id = f"GOV-{signature[:16]}"

        rec = GovernanceRecord(
            record_id=record_id,
            experiment_id=experiment_id,
            hypothesis_id=hypothesis_id,
            decision=decision,
            reviewer_id=reviewer_id.strip(),
            decision_timestamp=ts,
            decision_rationale=decision_rationale.strip(),
            evaluation_report_fingerprint=evaluation_report_fingerprint,
            baseline_policy_fingerprint=baseline_policy_fingerprint,
            rollback_plan=rollback_plan.strip(),
            governance_safeguards=safeguards,
            record_signature=signature,
        )

        self._append_record(rec)
        return rec


# ---------------------------------------------------------------------------
# High-level Review Workflow
# ---------------------------------------------------------------------------
def approve_from_report(
    report_path: Path,
    experiment_id: str,
    reviewer_id: str,
    rationale: str,
    registry: GovernanceRegistry,
    *,
    rollback_plan: str | None = None,
    allow_overfit_override: bool = False,
    timestamp_override: str | None = None,
) -> GovernanceRecord:
    """Approve a candidate experiment based on its evaluated report."""
    report_data = json.loads(report_path.read_text(encoding="utf-8"))
    report_fp = report_data.get("evidence_fingerprint") or digest(report_data)

    matching = [
        e for e in report_data.get("evaluated_experiments", [])
        if e.get("experiment_id") == experiment_id
    ]
    if not matching:
        raise ValueError(f"Experiment {experiment_id} not found in evaluation report")

    exp = matching[0]

    # Protect statistical validity: forbid approval of overfit candidates unless explicit override
    outcome = exp.get("generalization_outcome")
    if outcome == "OVERFIT_TRAIN_ONLY" and not allow_overfit_override:
        raise ValueError(
            f"Cannot approve experiment {experiment_id}: candidate overfits training and degrades out-of-sample"
        )
    if outcome == "CANDIDATE_FIT_UNAVAILABLE":
        raise ValueError(f"Cannot approve experiment {experiment_id}: candidate fitting failed on training data")

    hyp_id = exp.get("hypothesis_id", "UNKNOWN")
    policy_fp = report_data.get("evaluation_parameters", {}).get("policy_version", "baseline-v1.0")
    rb_plan = rollback_plan or "Revert candidate parameters; restore baseline heuristic priors"

    return registry.record_decision(
        experiment_id=experiment_id,
        hypothesis_id=hyp_id,
        decision=GovernanceDecision.APPROVED_FOR_PAPER_TESTING,
        reviewer_id=reviewer_id,
        decision_rationale=rationale,
        evaluation_report_fingerprint=report_fp,
        baseline_policy_fingerprint=policy_fp,
        rollback_plan=rb_plan,
        timestamp_override=timestamp_override,
    )


def reject_from_report(
    report_path: Path,
    experiment_id: str,
    reviewer_id: str,
    rationale: str,
    registry: GovernanceRegistry,
    *,
    timestamp_override: str | None = None,
) -> GovernanceRecord:
    """Explicitly reject a candidate experiment based on evaluation."""
    report_data = json.loads(report_path.read_text(encoding="utf-8"))
    report_fp = report_data.get("evidence_fingerprint") or digest(report_data)

    matching = [
        e for e in report_data.get("evaluated_experiments", [])
        if e.get("experiment_id") == experiment_id
    ]
    if not matching:
        raise ValueError(f"Experiment {experiment_id} not found in evaluation report")

    exp = matching[0]
    hyp_id = exp.get("hypothesis_id", "UNKNOWN")
    policy_fp = report_data.get("evaluation_parameters", {}).get("policy_version", "baseline-v1.0")

    return registry.record_decision(
        experiment_id=experiment_id,
        hypothesis_id=hyp_id,
        decision=GovernanceDecision.REJECTED,
        reviewer_id=reviewer_id,
        decision_rationale=rationale,
        evaluation_report_fingerprint=report_fp,
        baseline_policy_fingerprint=policy_fp,
        rollback_plan="N/A - Candidate Rejected",
        timestamp_override=timestamp_override,
    )


def revoke_and_rollback(
    experiment_id: str,
    reviewer_id: str,
    rationale: str,
    registry: GovernanceRegistry,
    *,
    timestamp_override: str | None = None,
) -> GovernanceRecord:
    """Revoke a previously approved experiment and record immediate rollback."""
    latest = registry.latest_state(experiment_id)
    if not latest:
        raise ValueError(f"Experiment {experiment_id} has no prior governance history")
    if latest.decision != GovernanceDecision.APPROVED_FOR_PAPER_TESTING:
        raise ValueError(f"Experiment {experiment_id} is not currently active (current state: {latest.decision})")

    return registry.record_decision(
        experiment_id=experiment_id,
        hypothesis_id=latest.hypothesis_id,
        decision=GovernanceDecision.REVOKED_ROLLED_BACK,
        reviewer_id=reviewer_id,
        decision_rationale=rationale,
        evaluation_report_fingerprint=latest.evaluation_report_fingerprint,
        baseline_policy_fingerprint=latest.baseline_policy_fingerprint,
        rollback_plan=f"EXECUTED_ROLLBACK: {latest.rollback_plan}",
        timestamp_override=timestamp_override,
    )
