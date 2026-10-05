"""Read-only historical sector-classification coverage report.

    python -m app.historical_data.sector_status [--symbol TCS] [--scheme NSE_INDEX_SECTOR] \
        [--from 2024-01-01T00:00:00+05:30 --to 2025-01-01T00:00:00+05:30] [--format text]

Per symbol and scheme: snapshot counts, verified/current-only split, earliest
and latest valid_from, the classification in force now, replay-covered
intervals (exactly what SectorArchive.classification_as_of resolves), gaps,
ambiguous overlaps, conflicts recorded by ingest runs or quarantine, periods
without a verified benchmark, and whether strict sector replay (classification
plus benchmark, no ambiguity, no gap) is safe over the requested range.
Never writes to the archive.
"""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

from app.backtesting.archives import ArchiveError
from app.backtesting.models import utc
from .models import RecordType, VerificationStatus
from .sector_archive import SectorArchive
from .sector_ingest import DEFAULT_ROOT, load_receipts
from .store import ArchiveCorruptionError, ArchiveStore

STATUS_SCHEMA_VERSION = "sector-status-v1.0"
STATUSES = ("HEALTHY", "PARTIAL", "UNAVAILABLE", "AMBIGUOUS", "CONFLICT", "NO_HISTORY", "CORRUPT")
EXIT_CODES = {"HEALTHY": 0, "PARTIAL": 1, "UNAVAILABLE": 1, "NO_HISTORY": 1, "AMBIGUOUS": 2, "CONFLICT": 2, "CORRUPT": 3}
_TICK = timedelta(microseconds=1)


def _iso(value):
    return value.isoformat() if value is not None else None


def _clip(segments, start, end):
    """Segments intersected with [start, end)."""
    clipped = []
    for segment in segments:
        lo, hi = max(segment["start"], start), min(segment["end"], end)
        if lo < hi:
            clipped.append(dict(segment, start=lo, end=hi))
    return clipped


def _gaps(segments, start, end):
    gaps, cursor = [], start
    for segment in sorted(segments, key=lambda s: s["start"]):
        if segment["start"] > cursor:
            gaps.append({"from": _iso(cursor), "until": _iso(segment["start"])})
        cursor = max(cursor, segment["end"])
    if cursor < end:
        gaps.append({"from": _iso(cursor), "until": _iso(end)})
    return gaps


def _conflicts(symbol, scheme, receipts, quarantined):
    found = {}
    for receipt in receipts:
        for result in receipt.get("results", []):
            if result.get("outcome") == "CONFLICT" and result.get("symbol") == symbol and result.get("scheme") == scheme:
                found[result["reason"]] = found.get(result["reason"], 0) + 1
    for row in quarantined:
        payload = row.get("payload") or {}
        if payload.get("symbol") == symbol and payload.get("scheme") == scheme:
            key = "QUARANTINED:" + str(row.get("reason"))
            found[key] = found.get(key, 0) + 1
    return dict(sorted(found.items()))


def scheme_report(archive, symbol, scheme, *, start, end, now, receipts, quarantined):
    records = [s for s in archive.snapshots(symbol) if s.scheme == scheme]
    count = lambda status: sum(1 for s in records if s.verification_status == status)
    verified = [s for s in records if s.is_verified]
    report = {"symbol": symbol, "scheme": scheme, "total_snapshots": len(records),
              "verified_snapshots": len(verified),
              "current_only_snapshots": count(VerificationStatus.CURRENT_ONLY_UNVERIFIED),
              "unverified_snapshots": count(VerificationStatus.UNVERIFIED),
              "earliest_valid_from": _iso(min((s.valid_from for s in verified), default=None)),
              "latest_valid_from": _iso(max((s.valid_from for s in verified), default=None)),
              "latest_sector": None, "latest_benchmark": None, "latest_state": None,
              "replay_intervals": [], "gaps": [], "overlaps": [], "missing_benchmark_periods": [],
              "conflicts": _conflicts(symbol, scheme, receipts, quarantined),
              "requested_range": None, "strict_sector_replay_safe": False}
    if not records:
        report["status"] = "NO_HISTORY"
        return report
    try:
        latest = archive.classification_as_of(symbol, now, scheme=scheme)
        report.update(latest_sector=latest.sector_id, latest_benchmark=latest.benchmark, latest_state="RESOLVED")
    except ArchiveError as error:
        report["latest_state"] = str(error)
    until = end if end is not None else now
    segments = archive.timeline(symbol, until=until, scheme=scheme)
    resolved = [s for s in segments if s["state"] == "RESOLVED"]
    report["replay_intervals"] = [{"from": _iso(s["start"]), "until": _iso(s["end"]), "sector_id": s["snapshot"].sector_id,
                                   "benchmark": s["snapshot"].benchmark, "source": s["snapshot"].source,
                                   "version": s["snapshot"].version} for s in resolved]
    range_start = start if start is not None else (segments[0]["start"] if segments else None)
    if range_start is None or range_start > until:
        report["status"] = "CONFLICT" if report["conflicts"] else "UNAVAILABLE"
        return report
    range_end = until + _TICK
    report["requested_range"] = {"from": _iso(range_start), "to": _iso(until)}
    window = _clip(segments, range_start, range_end)
    report["gaps"] = _gaps(window, range_start, range_end)
    report["overlaps"] = [{"from": _iso(s["start"]), "until": _iso(s["end"]), "state": s["state"]}
                          for s in window if s["state"] != "RESOLVED"]
    report["missing_benchmark_periods"] = [{"from": _iso(s["start"]), "until": _iso(s["end"]),
                                            "sector_id": s["snapshot"].sector_id}
                                           for s in window if s["state"] == "RESOLVED" and not s["snapshot"].benchmark]
    covered = [s for s in window if s["state"] == "RESOLVED" and s["snapshot"].benchmark]
    safe = bool(covered) and not report["gaps"] and not report["overlaps"] and not report["missing_benchmark_periods"]
    report["strict_sector_replay_safe"] = safe
    if report["conflicts"]:
        report["status"] = "CONFLICT"
    elif report["overlaps"]:
        report["status"] = "AMBIGUOUS"
    elif safe:
        report["status"] = "HEALTHY"
    elif not any(s["state"] == "RESOLVED" for s in window):
        report["status"] = "UNAVAILABLE"
    else:
        report["status"] = "PARTIAL"
    return report


def overall(entries):
    states = {e["status"] for e in entries}
    for status in ("CONFLICT", "AMBIGUOUS"):
        if status in states:
            return status
    if not entries or states == {"NO_HISTORY"}:
        return "NO_HISTORY"
    if states == {"HEALTHY"}:
        return "HEALTHY"
    if states <= {"UNAVAILABLE", "NO_HISTORY"}:
        return "UNAVAILABLE"
    return "PARTIAL"


def sector_status(root, symbols=(), *, scheme=None, start=None, end=None, now=None):
    now = utc(now) if now is not None else datetime.now(timezone.utc)
    start, end = (utc(start) if start is not None else None), (utc(end) if end is not None else None)
    root = Path(root)
    scheme = scheme.strip().upper() if scheme else None
    requested = sorted({s.strip().upper() for s in symbols if s.strip()})
    report = {"schema": STATUS_SCHEMA_VERSION, "generated_at": now.isoformat(), "archive_root": str(root),
              "scheme": scheme, "entries": []}
    if not root.exists():
        report.update(status="NO_HISTORY", integrity="NO_ARCHIVE",
                      entries=[{"symbol": s, "scheme": scheme, "status": "NO_HISTORY"} for s in requested])
        return report
    store = ArchiveStore(root)
    try:
        store.verify()
        receipts = load_receipts(root)
        quarantined = store.quarantined(RecordType.SECTOR)
        archive = SectorArchive(store)
        for symbol in requested or store.keys(RecordType.SECTOR):
            schemes = [scheme] if scheme else sorted({s.scheme for s in archive.snapshots(symbol)})
            if not schemes:
                report["entries"].append({"symbol": symbol, "scheme": None, "status": "NO_HISTORY", "total_snapshots": 0})
            for name in schemes:
                report["entries"].append(scheme_report(archive, symbol, name, start=start, end=end, now=now,
                                                       receipts=receipts, quarantined=quarantined))
    except (ArchiveCorruptionError, ValueError, KeyError) as error:
        report.update(status="CORRUPT", integrity="CORRUPT", detail=type(error).__name__, entries=[])
        return report
    report["integrity"] = "OK"
    report["status"] = overall(report["entries"])
    return report


def human(report):
    lines = [f"status: {report['status']} (integrity {report.get('integrity')})"]
    for e in report["entries"]:
        lines.append(f"{e['symbol']} [{e.get('scheme')}]: {e['status']}, verified {e.get('verified_snapshots', 0)}/"
                     f"{e.get('total_snapshots', 0)}, current-only {e.get('current_only_snapshots', 0)}, "
                     f"latest {e.get('latest_sector')} / {e.get('latest_benchmark')}, "
                     f"strict replay safe {e.get('strict_sector_replay_safe', False)}")
        for name in ("gaps", "overlaps", "missing_benchmark_periods"):
            for item in e.get(name, []):
                lines.append(f"  {name[:-1] if name != 'missing_benchmark_periods' else 'missing benchmark'} "
                             f"{item['from']} -> {item['until']}")
    return "\n".join(lines)


def _time(value):
    if value is None:
        return None
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise argparse.ArgumentTypeError("timestamps need a timezone offset")
    return stamp


def main(argv=None):
    parser = argparse.ArgumentParser(description="Report point-in-time sector classification coverage (read-only).")
    parser.add_argument("--archive-root", default=DEFAULT_ROOT)
    parser.add_argument("--symbol", action="append", default=[])
    parser.add_argument("--scheme")
    parser.add_argument("--from", dest="start", type=_time)
    parser.add_argument("--to", dest="end", type=_time)
    parser.add_argument("--format", choices=("json", "text"), default="json")
    args = parser.parse_args(argv)
    report = sector_status(args.archive_root, args.symbol, scheme=args.scheme, start=args.start, end=args.end)
    print(human(report) if args.format == "text" else json.dumps(report, indent=2, sort_keys=True))
    return EXIT_CODES[report["status"]]


if __name__ == "__main__":
    sys.exit(main())
