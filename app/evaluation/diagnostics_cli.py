"""Offline Learning & Diagnostics CLI.

Reads a completed strict-replay run directory (produced by the replay runner and
evaluated by forecast_evaluation.py) and writes structured diagnostic artifacts:

  diagnostics.json        -- failed predictions, missed winners, early exits,
                             calibration gaps, failure patterns, run metadata
  hypotheses.json         -- verified facts and generated (unverified) hypotheses
                             with strict epistemic separation
  candidate_experiments.json -- content-addressed reproducible experiment specs
                             with hard governance gates

Statistical safeguards
----------------------
- As-of cutoff is inherited from the replay run unless explicitly overridden;
  no future data enters the analysis.
- Horizon and split filtering respect the same purged boundaries enforced by
  the evaluation system; overlapping horizons or correlated observations are
  labelled and counted but not pooled without disclosure.
- All output is deterministic given the same run directory and options.
- Insufficient-sample states are propagated from EvaluationPolicy throughout.
- No production configuration, strategy weights, risk limits, or thresholds are
  modified or even imported.

Governance hard gates (enforced in learning.py ExperimentGovernance)
----------------------------------------------------------------------
  production_authority  = False  (always)
  requires_manual_approval = True (always)
  auto_deploy_permitted = False  (always)
  bypasses_risk_limits  = False  (always)
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.backtesting.models import canonical, digest
from .dataset import exclusion_counts
from .forecast_evaluation import load_run
from .learning import EvaluationPolicy, run_learning_analysis
from .policy import EvaluationPolicy  # noqa: F811  re-import for clarity


# ---------------------------------------------------------------------------
# Serialisation helpers
# ---------------------------------------------------------------------------

def _serialisable(obj: Any) -> Any:
    """Recursively coerce dataclass / tuple / datetime values to JSON-safe types."""
    if hasattr(obj, "__dataclass_fields__"):
        return {k: _serialisable(v) for k, v in asdict(obj).items()}
    if isinstance(obj, dict):
        return {k: _serialisable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_serialisable(v) for v in obj]
    if isinstance(obj, datetime):
        return obj.isoformat()
    return obj


def _write_json(path: Path, data: Any, *, overwrite: bool = False) -> None:
    """Write deterministic JSON to *path*; refuse silent overwrites by default."""
    text = canonical(data) + "\n"
    if overwrite:
        path.write_text(text, encoding="utf-8", newline="\n")
    else:
        path.open("x", encoding="utf-8", newline="\n").write(text)


# ---------------------------------------------------------------------------
# Row filtering (no look-ahead; same semantics as forecast_evaluation main)
# ---------------------------------------------------------------------------

def _filter_rows(
    rows: list[dict],
    *,
    horizon: str | None,
    split_start: str | None,
    split_end: str | None,
) -> tuple[list[dict], dict[str, int]]:
    """Return rows that satisfy optional horizon and time-split filters.

    *split_start* / *split_end* are ISO-8601 evaluation_time boundaries
    (inclusive start, exclusive end).  Filtering is applied using the
    evaluation_time field already frozen in each row — no future information
    is introduced.
    """
    filtered = []
    reasons: dict[str, int] = {}
    for r in rows:
        if horizon and r.get("horizon") != horizon:
            reasons["HORIZON_FILTER"] = reasons.get("HORIZON_FILTER", 0) + 1
            continue
        et = r.get("evaluation_time")
        if split_start and et is not None and et < split_start:
            reasons["BEFORE_SPLIT_START"] = reasons.get("BEFORE_SPLIT_START", 0) + 1
            continue
        if split_end and et is not None and et >= split_end:
            reasons["AT_OR_AFTER_SPLIT_END"] = reasons.get("AT_OR_AFTER_SPLIT_END", 0) + 1
            continue
        filtered.append(r)
    return filtered, reasons


# ---------------------------------------------------------------------------
# Main CLI entry point
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.evaluation.diagnostics_cli",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--run-directory",
        required=True,
        type=Path,
        help="Completed strict-replay run directory containing manifest.json and forward_labels.jsonl",
    )
    parser.add_argument(
        "--output-dir",
        required=True,
        type=Path,
        help="Directory to write diagnostics.json, hypotheses.json, candidate_experiments.json",
    )
    parser.add_argument(
        "--horizon",
        choices=("short_term", "medium_term", "long_term"),
        default=None,
        help="Restrict analysis to a single horizon (default: all horizons)",
    )
    parser.add_argument(
        "--split-start",
        default=None,
        help="ISO-8601 evaluation_time lower bound (inclusive); respects purged split boundaries",
    )
    parser.add_argument(
        "--split-end",
        default=None,
        help="ISO-8601 evaluation_time upper bound (exclusive); respects purged split boundaries",
    )
    parser.add_argument(
        "--as-of",
        default=None,
        help="Availability cutoff override; defaults to persisted labels_as_of from manifest",
    )
    parser.add_argument(
        "--min-samples",
        type=int,
        default=100,
        help="Minimum samples required before making strong diagnostic claims (default: 100)",
    )
    parser.add_argument(
        "--bins",
        type=int,
        default=10,
        help="Number of probability calibration buckets (default: 10)",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        default=False,
        help="Allow overwriting existing output files (default: refuse overwrite)",
    )
    parser.add_argument(
        "--generated-at",
        default=None,
        help="Explicit ISO-8601 timestamp for byte-identical reruns (default: now)",
    )
    args = parser.parse_args(argv)

    try:
        run_dir = args.run_directory.resolve()
        out_dir = args.output_dir.resolve()

        # Refuse to write output inside the immutable replay run directory
        if out_dir == run_dir or run_dir in out_dir.parents:
            parser.error("--output-dir must be outside the immutable replay run directory")

        out_dir.mkdir(parents=True, exist_ok=True)

        generated_at = (
            args.generated_at if args.generated_at
            else datetime.now(timezone.utc).isoformat()
        )

        # --- Phase 1: Load replay run ---
        dataset, label_policy, manifest = load_run(run_dir, as_of=args.as_of)

        # --- Phase 2: Extract rows for learning analysis ---
        all_rows: list[dict] = dataset.rows()
        dataset_fingerprint: str = dataset.fingerprint

        # --- Phase 3: Apply horizon / time-split filter (no look-ahead) ---
        rows, filter_counts = _filter_rows(
            all_rows,
            horizon=args.horizon,
            split_start=args.split_start,
            split_end=args.split_end,
        )

        # Determine temporal range from filtered rows
        eval_times = sorted(r["evaluation_time"] for r in rows if r.get("evaluation_time"))
        temporal_range = (eval_times[0], eval_times[-1]) if eval_times else ("UNKNOWN", "UNKNOWN")

        # --- Phase 4: Sample-state gate ---
        policy = EvaluationPolicy(
            min_samples=args.min_samples,
            bins=args.bins,
        )
        sample_count = len(rows)
        sample_state = policy.sample_state(sample_count)

        # --- Phase 5: Run learning analysis ---
        analysis = run_learning_analysis(
            rows,
            policy=policy,
            evidence_fingerprint=dataset_fingerprint,
        )

        # Horizon correlation advisory (overlapping horizons are labelled, not pooled silently)
        horizons_present = sorted({r.get("horizon") for r in rows if r.get("horizon")})
        horizon_advisory = None
        if len(horizons_present) > 1 and args.horizon is None:
            horizon_advisory = (
                "Multiple horizons present in analysis window. "
                "Observations for different horizons on the same symbol/date are correlated. "
                "Treat cross-horizon aggregates as indicative only."
            )

        # --- Phase 6: Build exclusion summary from dataset ---
        excl_counts = exclusion_counts(dataset)

        # ---------------------------------------------------------------
        # diagnostics.json
        # ---------------------------------------------------------------
        diagnostics_doc: dict = {
            "schema": "stock-intelligence-diagnostics-v1.0",
            "generated_at": generated_at,
            "run_metadata": {
                "run_id": manifest.get("run_id"),
                "run_directory": str(run_dir),
                "configuration_hash": manifest.get("configuration_hash"),
                "replay_snapshot_count": manifest.get("replay_snapshot_count"),
                "forward_label_count": manifest.get("forward_label_count"),
                "replay_failure_count": manifest.get("failure_count"),
                "manifest_status": manifest.get("status"),
                "labels_as_of": manifest.get("configuration", {}).get("labels_as_of"),
                "as_of_override": args.as_of,
            },
            "analysis_parameters": {
                "horizon_filter": args.horizon,
                "split_start": args.split_start,
                "split_end": args.split_end,
                "min_samples": args.min_samples,
                "bins": args.bins,
                "policy_version": policy.version,
            },
            "data_provenance": {
                "dataset_fingerprint": dataset_fingerprint,
                "evidence_fingerprint": analysis.get("evidence_fingerprint"),
                "total_eligible_rows": len(all_rows),
                "rows_after_filter": sample_count,
                "filter_exclusions": filter_counts,
                "dataset_exclusion_counts": excl_counts,
                "horizons_analysed": horizons_present,
                "temporal_range": list(temporal_range),
                "data_source": "SYNTHETIC_FIXTURE" if not all_rows else "REPLAY_RUN_ARCHIVE",
                "limitations": [
                    "All prediction and outcome data originate from historical replay; no live trading.",
                    "Forecasts use HEURISTIC_PRIOR calibration status only.",
                    *(
                        [horizon_advisory] if horizon_advisory else []
                    ),
                ],
            },
            "sample_state": sample_state,
            "analysis_status": analysis.get("status"),
            "summary": {
                "sample_count": sample_count,
                "failed_prediction_count": analysis.get("failed_prediction_count", 0),
                "missed_winner_count": analysis.get("missed_winner_count", 0),
                "early_exit_count": analysis.get("early_exit_count", 0),
                "failure_rate": (
                    analysis.get("failed_prediction_count", 0) / sample_count
                    if sample_count else None
                ),
                "missed_winner_rate": (
                    analysis.get("missed_winner_count", 0) / sample_count
                    if sample_count else None
                ),
            },
            "failed_predictions": analysis.get("diagnostics", {}).get("failed_sample", []),
            "missed_winners": analysis.get("diagnostics", {}).get("missed_sample", []),
            "early_exits": analysis.get("diagnostics", {}).get("early_exit_sample", []),
            "calibration_gaps": analysis.get("diagnostics", {}).get("calibration_gaps", []),
            "failure_patterns": analysis.get("patterns", []),
        }

        # ---------------------------------------------------------------
        # hypotheses.json
        # ---------------------------------------------------------------
        hypotheses_doc: dict = {
            "schema": "stock-intelligence-hypotheses-v1.0",
            "generated_at": generated_at,
            "evidence_fingerprint": analysis.get("evidence_fingerprint"),
            "epistemic_boundary": {
                "description": (
                    "verified_facts contain empirically observed, immutable, reproducible "
                    "measurements from the replay dataset. "
                    "hypotheses are candidate explanations; they are explicitly unverified "
                    "and must not be treated as authoritative until validated on an "
                    "untouched out-of-sample period."
                ),
                "verified_facts_are_immutable": True,
                "hypotheses_require_out_of_sample_validation": True,
                "hypotheses_must_not_auto_deploy": True,
            },
            "verified_facts": analysis.get("verified_facts", []),
            "hypotheses": analysis.get("hypotheses", []),
        }

        # ---------------------------------------------------------------
        # candidate_experiments.json
        # ---------------------------------------------------------------
        experiments_doc: dict = {
            "schema": "stock-intelligence-experiments-v1.0",
            "generated_at": generated_at,
            "evidence_fingerprint": analysis.get("evidence_fingerprint"),
            "governance_summary": {
                "production_authority": False,
                "requires_manual_approval": True,
                "auto_deploy_permitted": False,
                "bypasses_risk_limits": False,
                "approval_status": "PENDING_MANUAL_REVIEW",
                "notice": (
                    "All candidate experiments require manual human review and approval. "
                    "No experiment may be deployed to production automatically. "
                    "No experiment may bypass or relax risk limits. "
                    "Each experiment must be evaluated on an untouched out-of-sample "
                    "period before any approval is considered."
                ),
            },
            "candidate_experiments": analysis.get("candidate_experiments", []),
        }

        # ---------------------------------------------------------------
        # Write outputs
        # ---------------------------------------------------------------
        diag_path = out_dir / "diagnostics.json"
        hyp_path = out_dir / "hypotheses.json"
        exp_path = out_dir / "candidate_experiments.json"

        _write_json(diag_path, diagnostics_doc, overwrite=args.overwrite)
        _write_json(hyp_path, hypotheses_doc, overwrite=args.overwrite)
        _write_json(exp_path, experiments_doc, overwrite=args.overwrite)

        print(f"diagnostics_cli: wrote {diag_path}", file=sys.stderr)
        print(f"diagnostics_cli: wrote {hyp_path}", file=sys.stderr)
        print(f"diagnostics_cli: wrote {exp_path}", file=sys.stderr)
        print(
            f"diagnostics_cli: status={analysis.get('status')} "
            f"sample_state={sample_state} "
            f"samples={sample_count} "
            f"failed={analysis.get('failed_prediction_count', 0)} "
            f"missed={analysis.get('missed_winner_count', 0)} "
            f"early_exits={analysis.get('early_exit_count', 0)}",
            file=sys.stderr,
        )

    except (ValueError, TypeError, KeyError, OSError) as exc:
        parser.error(str(exc))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
