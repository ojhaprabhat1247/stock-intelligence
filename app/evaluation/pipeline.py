"""Continuous Learning & Research Pipeline Orchestrator.

Orchestrates the entire evaluation and research lifecycle across 6 rigorous stages:
  1. Archive Session Sequence & Continuity Audit (sequence_verifier)
  2. Offline Predictive Diagnostics & Failure Pattern Mining (learning)
  3. Epistemic Boundary Synthesis & Reproducible Experiment Design (learning)
  4. Out-of-Sample Candidate Experiment Validation & Overfit Safeguards (experiment_runner)
  5. Cryptographic Human-in-the-Loop Governance Synchronization (governance)
  6. Forward Paper / Shadow Prediction Resolution & Calibration Drift Tracking (shadow_ledger)

Enforces strict zero-leakage, purged walk-forward boundaries, deterministic outputs,
and immutable cryptographic governance ledgers. No production code, weights, or risk limits
are modified.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from statistics import mean
import sys
from typing import Any

from app.backtesting.models import EvaluationWindow, TimeSplit, canonical, digest, utc
from app.backtesting.policy import LABEL_POLICY
from app.historical_data.market_archive import MarketArchive
from app.historical_data.sequence_verifier import ArchiveSequenceAudit, audit_archive_sequence
from app.historical_data.store import ArchiveStore

from .experiment_runner import EvaluatedExperiment, run_experiment_suite
from .forecast_evaluation import load_run
from .governance import GovernanceDecision, GovernanceRecord, GovernanceRegistry
from .learning import (
    EvaluationExperiment,
    EvaluationPolicy,
    run_learning_analysis,
)
from .shadow_ledger import (
    ShadowPerformanceReport,
    ShadowPredictionLedger,
)

PIPELINE_SCHEMA = "stock-intelligence-pipeline-v1.0"


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PipelineConfig:
    archive_root: Path | str
    run_directory: Path | str | None = None
    dataset_rows: list[dict[str, Any]] | None = None
    shadow_ledger_dir: Path | str | None = None
    governance_dir: Path | str | None = None
    split_file: Path | str | None = None
    split: TimeSplit | None = None
    output_dir: Path | str | None = None
    symbols: list[str] | None = None
    exchange: str = "NSE"
    as_of: datetime | None = None
    horizon: str = "short_term"
    target_class: str = "UPSIDE"
    auto_propose_experiments: bool = True
    drift_threshold: float = 0.15
    max_acceptable_brier: float = 0.25
    generated_at: str | None = None


@dataclass(frozen=True)
class PipelineSummary:
    schema: str
    executed_at: str
    overall_status: str  # "HEALTHY" | "CAUTION" | "CRITICAL"
    archive_status: str
    diagnostics_status: str
    experiment_status: str
    governance_status: str
    shadow_status: str

    archive_audit: dict[str, Any] | None
    diagnostics: dict[str, Any] | None
    experiment_evaluations: list[dict[str, Any]]
    governance_records: list[dict[str, Any]]
    shadow_performance: dict[str, Any] | None

    critical_blockers: list[str]
    operational_warnings: list[str]
    governance_recommendations: list[str]


# ---------------------------------------------------------------------------
# Serialization Helper
# ---------------------------------------------------------------------------

def _to_json_safe(obj: Any) -> Any:
    if hasattr(obj, "__dataclass_fields__"):
        return {k: _to_json_safe(v) for k, v in asdict(obj).items()}
    if isinstance(obj, dict):
        return {k: _to_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_json_safe(v) for v in obj]
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    return obj


# ---------------------------------------------------------------------------
# Purged TimeSplit Construction Helper
# ---------------------------------------------------------------------------

def construct_default_purged_split(rows: list[dict[str, Any]], horizon_days: int = 5) -> TimeSplit | None:
    """Construct a default 3-way purged split from dataset rows if no explicit split is given."""
    eval_times = sorted({r["evaluation_time"] for r in rows if r.get("evaluation_time")})
    if len(eval_times) < 30:
        return None

    dt_times = [datetime.fromisoformat(t) for t in eval_times]
    t_start, t_end = dt_times[0], dt_times[-1]
    total_delta = t_end - t_start
    if total_delta.days < 40:
        return None

    # Strict chronological partition with explicit forward maturity purge:
    # train.labels_end < val.start and val.labels_end < test.start
    t_train_end = t_start + total_delta * 0.40
    t_train_labels = t_train_end + timedelta(days=horizon_days)

    t_val_start = t_train_labels + timedelta(days=1)
    t_val_end = t_val_start + total_delta * 0.20
    t_val_labels = t_val_end + timedelta(days=horizon_days)

    t_test_start = t_val_labels + timedelta(days=1)
    t_test_end = t_end
    t_test_labels = t_test_end + timedelta(days=horizon_days)

    if t_val_start >= t_val_end or t_test_start >= t_test_end:
        return None

    return TimeSplit(
        train=EvaluationWindow(t_start, t_train_end, t_train_labels),
        validation=EvaluationWindow(t_val_start, t_val_end, t_val_labels),
        test=EvaluationWindow(t_test_start, t_test_end, t_test_labels),
    )


class DatasetWrapper:
    """Lightweight wrapper when raw dataset rows are passed to the pipeline."""
    def __init__(self, rows: list[dict[str, Any]]):
        self._rows = rows
        self.identity_json = json.dumps({
            "label_policy": {
                "horizons": [{"name": "short_term"}, {"name": "medium_term"}, {"name": "long_term"}]
            }
        })

    def rows(self) -> list[dict[str, Any]]:
        return self._rows


# ---------------------------------------------------------------------------
# Pipeline Execution Engine
# ---------------------------------------------------------------------------

class ResearchPipeline:
    def __init__(self, config: PipelineConfig):
        self.config = config

    def execute(self) -> PipelineSummary:
        executed_at = self.config.generated_at or datetime.now(timezone.utc).isoformat()
        critical_blockers: list[str] = []
        operational_warnings: list[str] = []
        governance_recommendations: list[str] = []

        # -------------------------------------------------------------------
        # Stage 1: Archive Sequence & Continuity Verification
        # -------------------------------------------------------------------
        archive_root_path = Path(self.config.archive_root)
        archive_audit_dict: dict[str, Any] | None = None
        archive_status = "UNKNOWN"

        audit_as_of = self.config.as_of
        if audit_as_of is None and executed_at:
            audit_as_of = datetime.fromisoformat(executed_at)

        if archive_root_path.exists():
            audit = audit_archive_sequence(
                archive_root_path,
                symbols=self.config.symbols,
                exchange=self.config.exchange,
                as_of=audit_as_of,
            )
            archive_audit_dict = _to_json_safe(audit)
            if audit.symbols_evaluated_count == 0:
                archive_status = "NO_ARCHIVED_DATA"
                critical_blockers.append("No symbols found in historical archive.")
            elif audit.ready_for_replay_count == audit.symbols_evaluated_count and audit.gaps_detected_count == 0:
                archive_status = "CONTINUOUS_NO_GAPS"
            elif any(
                not (s.get("technical_lookback_ready") if isinstance(s, dict) else s.technical_lookback_ready)
                for s in audit.symbols.values()
            ):
                archive_status = "INSUFFICIENT_LOOKBACK"
                critical_blockers.append("Archive contains symbols with insufficient lookback bars (<6) for replay.")
            elif audit.gaps_detected_count > 0:
                archive_status = "GAPS_DETECTED"
                operational_warnings.append(f"Archive contains {audit.gaps_detected_count} symbol(s) with session gaps requiring backfill.")
            else:
                archive_status = "PARTIALLY_READY"
        else:
            archive_status = "ARCHIVE_PATH_NOT_FOUND"
            critical_blockers.append(f"Archive root does not exist: {archive_root_path}")

        # -------------------------------------------------------------------
        # Stage 2 & 3: Predictive Diagnostics & Epistemic Boundaries
        # -------------------------------------------------------------------
        rows: list[dict[str, Any]] = []
        dataset_fp = ""
        dataset_obj: Any = None
        if self.config.dataset_rows is not None:
            rows = self.config.dataset_rows
            dataset_fp = digest(rows)
        elif self.config.run_directory and Path(self.config.run_directory).exists():
            dataset_obj, _, _ = load_run(Path(self.config.run_directory), as_of=self.config.as_of)
            rows = dataset_obj.rows()
            dataset_fp = dataset_obj.fingerprint

        diagnostics_result: dict[str, Any] | None = None
        diagnostics_status = "NO_EVALUATION_DATA"
        candidate_experiments: list[dict[str, Any]] = []

        if rows:
            analysis = run_learning_analysis(
                rows,
                policy=EvaluationPolicy(),
                evidence_fingerprint=dataset_fp,
            )
            diagnostics_result = _to_json_safe(analysis)
            candidate_experiments = analysis.get("candidate_experiments", [])
            diagnostics_obj = analysis.get("diagnostics", {})
            gaps = diagnostics_obj.get("calibration_gaps", [])
            patterns = analysis.get("patterns", [])

            if gaps:
                diagnostics_status = "CALIBRATION_GAPS_DETECTED"
                operational_warnings.append(f"Detected {len(gaps)} calibration gap(s) in prediction probabilities.")
            elif patterns:
                diagnostics_status = "FAILURE_PATTERNS_MINED"
                operational_warnings.append(f"Mined {len(patterns)} recurring failure pattern(s).")
            else:
                diagnostics_status = "WELL_CALIBRATED"

        # -------------------------------------------------------------------
        # Stage 4: Out-of-Sample Candidate Experiment Validation
        # -------------------------------------------------------------------
        experiment_evaluations: list[dict[str, Any]] = []
        experiment_status = "NO_CANDIDATES"

        if candidate_experiments and rows and self.config.auto_propose_experiments:
            split = self.config.split
            if split is None and self.config.split_file:
                split = load_split_file(Path(self.config.split_file))
            if split is None:
                split = construct_default_purged_split(rows)

            if split is not None:
                ds_obj = dataset_obj if dataset_obj is not None else DatasetWrapper(rows)
                suite_res = run_experiment_suite(
                    candidate_experiments,
                    ds_obj,
                    split,
                    horizon=self.config.horizon,
                    target=self.config.target_class,
                    evidence_fingerprint=dataset_fp,
                    generated_at=executed_at,
                )
                experiment_evaluations = _to_json_safe(suite_res.get("evaluated_experiments", []))

                has_overfit = any("OVERFIT_TRAIN_ONLY" in exp.get("diagnoses", []) for exp in experiment_evaluations)
                has_improved = any(
                    exp.get("out_of_sample_validation_improvement", 0) > 0 and exp.get("out_of_sample_test_improvement", 0) > 0
                    for exp in experiment_evaluations
                )

                if has_overfit:
                    experiment_status = "OVERFIT_DETECTED"
                    operational_warnings.append("One or more candidate experiments suffered from OVERFIT_TRAIN_ONLY.")
                elif has_improved:
                    experiment_status = "GENERALIZED_OOS_IMPROVEMENT"
                else:
                    experiment_status = "EVALUATED_NO_IMPROVEMENT"
            else:
                experiment_status = "INSUFFICIENT_TEMPORAL_SPAN_FOR_SPLIT"
                operational_warnings.append("Dataset span is insufficient to construct a purged walk-forward split.")

        # -------------------------------------------------------------------
        # Stage 5: Forward Shadow Resolution & Drift Audit
        # -------------------------------------------------------------------
        shadow_performance_dict: dict[str, Any] | None = None
        shadow_status = "NO_SHADOW_DATA"

        if self.config.shadow_ledger_dir and Path(self.config.shadow_ledger_dir).exists() and archive_root_path.exists():
            store = ArchiveStore(archive_root_path)
            market = MarketArchive(store)
            ledger = ShadowPredictionLedger(self.config.shadow_ledger_dir)

            as_of_val = (
                self.config.as_of.date().isoformat()
                if self.config.as_of
                else (executed_at[:10] if executed_at else date.today().isoformat())
            )
            # Resolve pending forward predictions
            ledger.resolve_pending(market, as_of_date=as_of_val)

            # Evaluate forward tracking performance & calibration drift
            perf = ledger.evaluate_performance()
            shadow_performance_dict = _to_json_safe(perf)

            if perf.calibration_drift_detected:
                shadow_status = "CALIBRATION_DRIFT_ALERT"
                critical_blockers.append("Forward calibration drift detected in shadow testing window.")
                governance_recommendations.append("Advising immediate governance review: forward calibration drift detected.")
            elif perf.brier_score is not None and perf.brier_score > self.config.max_acceptable_brier:
                shadow_status = "HIGH_PREDICTION_ERROR"
                critical_blockers.append(
                    f"Forward Brier score ({perf.brier_score:.3f}) exceeds threshold ({self.config.max_acceptable_brier})."
                )
                governance_recommendations.append("Advising model governance review: forward error exceeds acceptable threshold.")
            elif perf.repeated_failures:
                shadow_status = "REPEATED_FAILURES_DETECTED"
                operational_warnings.append(
                    f"Repeated prediction failures detected for symbol(s): {', '.join(s['symbol'] for s in perf.repeated_failures)}"
                )
            else:
                shadow_status = "STABLE"

        # -------------------------------------------------------------------
        # Stage 6: Governance Synchronization
        # -------------------------------------------------------------------
        governance_status = "STABLE"
        governance_records_list: list[dict[str, Any]] = []

        if self.config.governance_dir:
            registry = GovernanceRegistry(self.config.governance_dir)
            active_approved = registry.active_approved()

            # Check if shadow ledger advises revocation
            if shadow_performance_dict and shadow_performance_dict.get("governance_recommendation") == "ADVISE_GOVERNANCE_REVOCATION_PERFORMANCE_DEGRADED":
                governance_status = "REVOCATION_ADVISED"
                for approved in active_approved:
                    governance_recommendations.append(
                        f"Revoke active experiment {approved.experiment_id} due to forward shadow degradation."
                    )

            # Auto-record overfit candidate rejections
            for exp in experiment_evaluations:
                exp_id = exp.get("experiment_id", "")
                if "OVERFIT_TRAIN_ONLY" in exp.get("diagnoses", []):
                    existing = registry.latest_state(exp_id)
                    if existing is None:
                        rec = registry.record_decision(
                            experiment_id=exp_id,
                            hypothesis_id=exp.get("hypothesis_id", "UNKNOWN"),
                            decision=GovernanceDecision.REJECTED,
                            reviewer_id="PIPELINE_AUTOMATED_OVERFIT_GUARD",
                            decision_rationale="Automatically rejected: in-sample gains failed out-of-sample generalization (OVERFIT_TRAIN_ONLY).",
                            evaluation_report_fingerprint=digest(exp),
                            baseline_policy_fingerprint=dataset_fp or "UNKNOWN",
                            rollback_plan="Candidate parameter rejected; retain frozen baseline.",
                            timestamp_override=executed_at,
                        )
                        governance_records_list.append(_to_json_safe(rec))
                elif exp.get("out_of_sample_validation_improvement", 0) > 0:
                    governance_recommendations.append(
                        f"Candidate experiment {exp_id} demonstrated verified OOS improvement; pending manual governance review."
                    )
                    if governance_status != "REVOCATION_ADVISED":
                        governance_status = "PROPOSALS_PENDING_REVIEW"

            # Load full records list
            governance_records_list = [_to_json_safe(r) for r in registry.records()]

        # -------------------------------------------------------------------
        # Synthesize System Epistemic Health
        # -------------------------------------------------------------------
        if critical_blockers:
            overall_status = "CRITICAL"
        elif operational_warnings or governance_status == "PROPOSALS_PENDING_REVIEW":
            overall_status = "CAUTION"
        else:
            overall_status = "HEALTHY"

        summary = PipelineSummary(
            schema=PIPELINE_SCHEMA,
            executed_at=executed_at,
            overall_status=overall_status,
            archive_status=archive_status,
            diagnostics_status=diagnostics_status,
            experiment_status=experiment_status,
            governance_status=governance_status,
            shadow_status=shadow_status,
            archive_audit=archive_audit_dict,
            diagnostics=diagnostics_result,
            experiment_evaluations=experiment_evaluations,
            governance_records=governance_records_list,
            shadow_performance=shadow_performance_dict,
            critical_blockers=critical_blockers,
            operational_warnings=operational_warnings,
            governance_recommendations=governance_recommendations,
        )

        # Write output artifacts if directory configured
        if self.config.output_dir:
            out_path = Path(self.config.output_dir)
            out_path.mkdir(parents=True, exist_ok=True)
            self._write_artifacts(out_path, summary)

        return summary

    def _write_artifacts(self, out_path: Path, summary: PipelineSummary) -> None:
        # 1. JSON summary
        json_file = out_path / "pipeline_summary.json"
        json_file.write_text(canonical(_to_json_safe(summary)), encoding="utf-8")

        # 2. Markdown research & diagnostic audit report
        md_file = out_path / "RESEARCH_AUDIT_REPORT.md"
        md_file.write_text(generate_markdown_report(summary), encoding="utf-8")


# ---------------------------------------------------------------------------
# Markdown Report Generator
# ---------------------------------------------------------------------------

def generate_markdown_report(summary: PipelineSummary) -> str:
    lines: list[str] = [
        f"# Stock Intelligence — Continuous Research & Evaluation Audit",
        f"",
        f"> **Executed At**: `{summary.executed_at}` | **Overall Status**: **`{summary.overall_status}`**",
        f"",
        f"---",
        f"",
        f"## 1. System Health & Executive Summary",
        f"",
        f"| Dimension | Status | Notes |",
        f"|---|---|---|",
        f"| **Historical Archive Continuity** | `{summary.archive_status}` | Checked against official NSE exchange trading calendar |",
        f"| **Predictive Diagnostics** | `{summary.diagnostics_status}` | Post-mortem failure mining & calibration analysis |",
        f"| **Candidate Experiments (OOS)** | `{summary.experiment_status}` | Evaluated strictly out-of-sample with purge guards |",
        f"| **Governance Ledger** | `{summary.governance_status}` | Immutable cryptographic signoff & rollback records |",
        f"| **Forward Shadow Testing** | `{summary.shadow_status}` | Session-gated forward outcome resolution & drift audit |",
        f"",
    ]

    if summary.critical_blockers:
        lines.extend([
            f"### Critical Blockers",
            *[f"- **CRITICAL**: {b}" for b in summary.critical_blockers],
            f"",
        ])

    if summary.operational_warnings:
        lines.extend([
            f"### Operational Warnings",
            *[f"- {w}" for w in summary.operational_warnings],
            f"",
        ])

    if summary.governance_recommendations:
        lines.extend([
            f"### Governance Directives",
            *[f"- {g}" for g in summary.governance_recommendations],
            f"",
        ])

    # Archive Details
    if summary.archive_audit and summary.archive_audit.get("symbols"):
        lines.extend([
            f"---",
            f"",
            f"## 2. Archive Continuity & Sequence Audit",
            f"",
            f"| Symbol | Start Date | End Date | Bars | Expected | Gaps | Lookback Ready | ShortTerm Ready | Diagnosis |",
            f"|---|---|---|---|---|---|---|---|---|",
        ])
        for sym, d in summary.archive_audit["symbols"].items():
            lines.append(
                f"| `{sym}` | {d.get('start_date')} | {d.get('end_date')} | {d.get('captured_sessions_count')} | "
                f"{d.get('expected_trading_days_count')} | {d.get('missing_sessions_count')} | "
                f"{'YES' if d.get('technical_lookback_ready') else 'NO'} | "
                f"{'YES' if d.get('short_term_mature') else 'NO'} | `{d.get('readiness_diagnosis')}` |"
            )
        lines.append("")

    # Diagnostics & Epistemic Boundaries
    if summary.diagnostics:
        facts = summary.diagnostics.get("verified_facts", [])
        hypotheses = summary.diagnostics.get("hypotheses", [])
        patterns = summary.diagnostics.get("patterns", [])
        lines.extend([
            f"---",
            f"",
            f"## 3. Epistemic Boundaries & Failure Patterns",
            f"",
            f"### Verified Empirical Facts ({len(facts)})",
            *[
                f"- **Fact**: {f.get('statement')} (Horizon: `{f.get('horizon')}`, Confidence: {f.get('confidence_score') * 100:.1f}%)"
                if f.get('confidence_score') is not None
                else f"- **Fact**: {f.get('statement')} (Horizon: `{f.get('horizon')}`)"
                for f in facts[:5]
            ],
            f"",
            f"### Unverified Hypotheses ({len(hypotheses)})",
            *[f"- **Hypothesis** (`{h.get('hypothesis_id')}`): {h.get('statement')}" for h in hypotheses[:5]],
            f"",
            f"### Mined Failure Patterns ({len(patterns)})",
            *[f"- **Pattern** (`{p.get('pattern_id')}`): {p.get('pattern_type')} affecting {p.get('affected_count')} rows — `{p.get('description')}`" for p in patterns[:5]],
            f"",
        ])

    # Out-of-Sample Experiments
    if summary.experiment_evaluations:
        lines.extend([
            f"---",
            f"",
            f"## 4. Candidate Experiments & Generalization Safeguards",
            f"",
            f"| Experiment ID | Type | Train Brier Imp. | Val Brier Imp. | Test Brier Imp. | Diagnoses |",
            f"|---|---|---|---|---|---|",
        ])
        for exp in summary.experiment_evaluations:
            lines.append(
                f"| `{exp.get('experiment_id')}` | `{exp.get('candidate_type')}` | "
                f"{exp.get('in_sample_train_improvement', 0):+.4f} | "
                f"{exp.get('out_of_sample_validation_improvement', 0):+.4f} | "
                f"{exp.get('out_of_sample_test_improvement', 0):+.4f} | "
                f"`{','.join(exp.get('diagnoses', []))}` |"
            )
        lines.append("")

    # Shadow Performance
    if summary.shadow_performance:
        sp = summary.shadow_performance
        lines.extend([
            f"---",
            f"",
            f"## 5. Forward Shadow Tracking & Calibration Drift",
            f"",
            f"- **Resolved Forward Outcomes**: {sp.get('resolved_count')}",
            f"- **Forward Brier Score**: `{sp.get('brier_score')}`",
            f"- **Forward Calibration Drift Detected**: `{sp.get('calibration_drift_detected')}`",
            f"- **Shadow Governance Recommendation**: `{sp.get('governance_recommendation')}`",
            f"",
        ])

    lines.extend([
        f"---",
        f"",
        f"## 6. Architectural Invariants Enforced",
        f"- **Zero Production Leakage**: All fitted candidate parameters, diagnostics, and ledgers remain purely in research / evaluation scope.",
        f"- **Purged Splitting**: Purged time-split enforced between training and validation/test windows.",
        f"- **Cryptographic Auditing**: Every proposal and decision is content-addressed and signed with sha256.",
        f"- **Fail-Closed Governance**: Auto-deployment is strictly disabled; manual quant review required for all candidate adoptions.",
    ])

    return "\n".join(lines)
