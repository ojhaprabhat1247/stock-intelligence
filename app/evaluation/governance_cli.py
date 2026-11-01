"""Command-line interface for human-in-the-loop experiment governance.

Subcommands:
  approve   Approve an evaluated candidate experiment for paper/shadow testing
  reject    Explicitly record rejection of an evaluated candidate experiment
  revoke    Revoke an active approved experiment and trigger immediate rollback
  status    List active approvals, rejections, revocations, and registry integrity
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from app.backtesting.models import canonical
from .governance import (
    GovernanceRegistry,
    approve_from_report,
    reject_from_report,
    revoke_and_rollback,
)


def _cmd_approve(args: argparse.Namespace) -> int:
    registry = GovernanceRegistry(args.registry_dir)
    rec = approve_from_report(
        args.report,
        args.experiment_id,
        args.reviewer,
        args.rationale,
        registry,
        rollback_plan=args.rollback_plan,
        allow_overfit_override=args.allow_overfit_override,
        timestamp_override=args.timestamp,
    )
    print(
        f"governance_cli: APPROVED experiment '{rec.experiment_id}' "
        f"record_id='{rec.record_id}' reviewer='{rec.reviewer_id}'",
        file=sys.stderr,
    )
    print(canonical(rec.__dict__))
    return 0


def _cmd_reject(args: argparse.Namespace) -> int:
    registry = GovernanceRegistry(args.registry_dir)
    rec = reject_from_report(
        args.report,
        args.experiment_id,
        args.reviewer,
        args.rationale,
        registry,
        timestamp_override=args.timestamp,
    )
    print(
        f"governance_cli: REJECTED experiment '{rec.experiment_id}' "
        f"record_id='{rec.record_id}' reviewer='{rec.reviewer_id}'",
        file=sys.stderr,
    )
    print(canonical(rec.__dict__))
    return 0


def _cmd_revoke(args: argparse.Namespace) -> int:
    registry = GovernanceRegistry(args.registry_dir)
    rec = revoke_and_rollback(
        args.experiment_id,
        args.reviewer,
        args.rationale,
        registry,
        timestamp_override=args.timestamp,
    )
    print(
        f"governance_cli: REVOKED experiment '{rec.experiment_id}' "
        f"rollback executed record_id='{rec.record_id}'",
        file=sys.stderr,
    )
    print(canonical(rec.__dict__))
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    registry = GovernanceRegistry(args.registry_dir)
    all_recs = registry.records()
    active = registry.active_approved()

    summary = {
        "registry_directory": str(registry.directory),
        "total_records": len(all_recs),
        "active_approved_count": len(active),
        "active_approved_experiments": [r.experiment_id for r in active],
        "all_decisions": [
            {
                "record_id": r.record_id,
                "experiment_id": r.experiment_id,
                "decision": r.decision,
                "reviewer": r.reviewer_id,
                "timestamp": r.decision_timestamp,
                "rationale": r.decision_rationale,
            }
            for r in all_recs
        ],
    }
    print(canonical(summary))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.evaluation.governance_cli",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # Approve
    p_app = subparsers.add_parser("approve", help="Approve an evaluated experiment for paper testing")
    p_app.add_argument("--report", required=True, type=Path, help="Path to experiment_evaluation_report.json")
    p_app.add_argument("--experiment-id", required=True, help="ID of the experiment to approve")
    p_app.add_argument("--reviewer", required=True, help="Reviewer identity / email / handle")
    p_app.add_argument("--rationale", required=True, help="Reviewer justification for approval")
    p_app.add_argument("--registry-dir", required=True, type=Path, help="Directory storing governance registry")
    p_app.add_argument("--rollback-plan", default=None, help="Explicit rollback plan")
    p_app.add_argument("--allow-overfit-override", action="store_true", default=False)
    p_app.add_argument("--timestamp", default=None, help="Aware ISO timestamp override for testing")
    p_app.set_defaults(func=_cmd_approve)

    # Reject
    p_rej = subparsers.add_parser("reject", help="Explicitly reject an evaluated experiment")
    p_rej.add_argument("--report", required=True, type=Path, help="Path to experiment_evaluation_report.json")
    p_rej.add_argument("--experiment-id", required=True, help="ID of the experiment to reject")
    p_rej.add_argument("--reviewer", required=True, help="Reviewer identity / email / handle")
    p_rej.add_argument("--rationale", required=True, help="Reviewer justification for rejection")
    p_rej.add_argument("--registry-dir", required=True, type=Path, help="Directory storing governance registry")
    p_rej.add_argument("--timestamp", default=None, help="Aware ISO timestamp override for testing")
    p_rej.set_defaults(func=_cmd_reject)

    # Revoke / Rollback
    p_rev = subparsers.add_parser("revoke", help="Revoke active approved experiment and trigger rollback")
    p_rev.add_argument("--experiment-id", required=True, help="ID of the approved experiment to revoke")
    p_rev.add_argument("--reviewer", required=True, help="Reviewer identity / email / handle")
    p_rev.add_argument("--rationale", required=True, help="Reviewer justification for rollback")
    p_rev.add_argument("--registry-dir", required=True, type=Path, help="Directory storing governance registry")
    p_rev.add_argument("--timestamp", default=None, help="Aware ISO timestamp override for testing")
    p_rev.set_defaults(func=_cmd_revoke)

    # Status
    p_stat = subparsers.add_parser("status", help="Show registry status and active approvals")
    p_stat.add_argument("--registry-dir", required=True, type=Path, help="Directory storing governance registry")
    p_stat.set_defaults(func=_cmd_status)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, KeyError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
