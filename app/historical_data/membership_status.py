"""Read-only point-in-time membership coverage report.

    python -m app.historical_data.membership_status [--universe-id NSE_NIFTY_50] [--format text]

Survivorship-free is only reported inside verified, gap-free coverage; outside
coverage the universe is UNAVAILABLE for strict replay.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

from app.backtesting.models import utc
from .membership import MembershipError, universe_definition
from .membership_ingest import DEFAULT_ROOT, load_receipts
from .models import RecordType, SurvivorshipStatus, VerificationStatus
from .store import ArchiveCorruptionError, ArchiveStore
from .universe_archive import UniverseArchive

STATUS_SCHEMA_VERSION = "membership-status-v1.0"
EXIT_CODES = {"COVERED": 0, "PARTIAL": 1, "NO_HISTORY": 1, "CORRUPT": 3}


def _iso(value):
    return value.isoformat() if value is not None else None


def universe_report(store, universe_id, now, receipts, quarantined):
    archive = UniverseArchive(store)
    try:
        definition = universe_definition(universe_id)
        kind, nominal = definition.kind.value, definition.nominal_size
    except MembershipError:
        kind, nominal = "UNREGISTERED", None
    snapshots = archive.snapshots(universe_id)
    verified = [s for s in snapshots if s.is_verified and s.available_at is not None]
    by_version = {s.version + ":" + s.content_hash[:12]: s for s in verified}
    intervals = archive.membership_snapshots(universe_id, until=now)
    open_end = now + timedelta(microseconds=1)
    rows, gaps, used = [], [], []
    for position, item in enumerate(intervals):
        source = by_version[item.version]
        used.append(source)
        rows.append({"from": _iso(item.available_at), "until": None if item.valid_until == open_end else _iso(item.valid_until),
                     "membership_as_of": _iso(item.membership_as_of), "version": source.version,
                     "symbol_count": len(item.symbols), "includes_delisted": item.includes_delisted,
                     "survivorship_status": source.survivorship_status.value})
        if position and intervals[position - 1].valid_until < item.available_at:
            gaps.append({"from": _iso(intervals[position - 1].valid_until), "until": _iso(item.available_at)})
    coverage = None
    if intervals:
        coverage = {"from": _iso(intervals[0].available_at),
                    "until": None if intervals[-1].valid_until == open_end else _iso(intervals[-1].valid_until),
                    "open_ended": intervals[-1].valid_until == open_end}
    if not used:
        survivorship = "UNAVAILABLE"
    elif all(s.survivorship_status == SurvivorshipStatus.SURVIVORSHIP_FREE_VERIFIED for s in used) and not gaps:
        survivorship = "SURVIVORSHIP_FREE_VERIFIED_WITHIN_COVERAGE"
    else:
        survivorship = "PARTIAL_SURVIVORSHIP_COVERAGE"
    delisted = {s.includes_delisted for s in used}
    warnings = []
    if coverage and coverage["open_ended"]:
        latest = max(used, key=lambda s: (s.available_at, s.membership_as_of))
        warnings.append({"code": "LATEST_SNAPSHOT_CARRIED_FORWARD_UNTIL_SUCCESSOR",
                         "age_days": (now - max(latest.membership_as_of, latest.available_at)).days})
    source_gaps = list(gaps)
    if coverage:
        source_gaps.insert(0, {"from": None, "until": coverage["from"]})
    outcomes, reasons = {}, {}
    for receipt in receipts:
        for result in receipt.get("results", []):
            if result.get("universe_id") == universe_id:
                outcomes[result["outcome"]] = outcomes.get(result["outcome"], 0) + 1
                if result.get("reason"):
                    reasons[result["reason"]] = reasons.get(result["reason"], 0) + 1
    quarantine = {}
    for row in quarantined:
        if (row.get("payload") or {}).get("universe_id") == universe_id:
            quarantine[row["reason"]] = quarantine.get(row["reason"], 0) + 1
    counts = {status.value: sum(1 for s in snapshots if s.verification_status == status) for status in VerificationStatus}
    return {"universe_id": universe_id, "kind": kind, "nominal_size": nominal,
            "snapshot_counts": counts, "verified_snapshots": len(verified),
            "earliest_effective": _iso(min((s.membership_as_of for s in verified), default=None)),
            "latest_effective": _iso(max((s.membership_as_of for s in verified), default=None)),
            "replay_coverage": coverage, "intervals": rows, "coverage_gaps": source_gaps,
            "includes_delisted": None if not delisted else "ALL" if delisted == {True} else "NONE" if delisted == {False} else "SOME",
            "survivorship_status": survivorship, "outside_coverage": "UNAVAILABLE_FOR_STRICT_REPLAY",
            "ingest_outcomes": dict(sorted(outcomes.items())), "ingest_reasons": dict(sorted(reasons.items())),
            "quarantined": dict(sorted(quarantine.items())), "warnings": warnings}


def membership_status(root, universe_ids=(), *, now=None):
    now = utc(now) if now is not None else datetime.now(timezone.utc)
    root = Path(root)
    report = {"schema": STATUS_SCHEMA_VERSION, "generated_at": now.isoformat(), "archive_root": str(root),
              "universes": []}
    requested = sorted({u.strip().upper() for u in universe_ids if u.strip()})
    if not root.exists():
        report.update(status="NO_HISTORY", integrity="NO_ARCHIVE",
                      universes=[{"universe_id": u, "survivorship_status": "UNAVAILABLE", "replay_coverage": None}
                                 for u in requested])
        return report
    store = ArchiveStore(root)
    try:
        store.verify()
        receipts = load_receipts(root)
        quarantined = store.quarantined(RecordType.UNIVERSE)
        ids = requested or store.keys(RecordType.UNIVERSE)
        report["universes"] = [universe_report(store, u, now, receipts, quarantined) for u in ids]
    except (ArchiveCorruptionError, ValueError, KeyError) as error:
        report.update(status="CORRUPT", integrity="CORRUPT", detail=type(error).__name__)
        return report
    report["integrity"] = "OK"
    covered = [u for u in report["universes"] if u["replay_coverage"]]
    if not covered:
        report["status"] = "NO_HISTORY"
    elif len(covered) < len(report["universes"]) or any(len(u["coverage_gaps"]) > 1 for u in covered):
        report["status"] = "PARTIAL"
    else:
        report["status"] = "COVERED"
    return report


def human(report):
    lines = [f"status: {report['status']} (integrity {report.get('integrity')})"]
    for u in report["universes"]:
        coverage = u.get("replay_coverage")
        span = f"{coverage['from']} -> {coverage['until'] or 'open (until successor)'}" if coverage else "none"
        lines.append(f"{u['universe_id']}: verified snapshots {u.get('verified_snapshots', 0)}, coverage {span}, "
                     f"survivorship {u['survivorship_status']}")
        for gap in u.get("coverage_gaps", [])[1:]:
            lines.append(f"  gap {gap['from']} -> {gap['until']}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Report point-in-time universe membership coverage (read-only).")
    parser.add_argument("--archive-root", default=DEFAULT_ROOT)
    parser.add_argument("--universe-id", action="append", default=[])
    parser.add_argument("--format", choices=("json", "text"), default="json")
    args = parser.parse_args(argv)
    report = membership_status(args.archive_root, args.universe_id)
    print(human(report) if args.format == "text" else json.dumps(report, indent=2, sort_keys=True))
    return EXIT_CODES[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
