"""Offline, fail-closed ingestion of historical sector-classification source files.

    python -m app.historical_data.sector_ingest --source-file notice.csv --scheme NSE_INDEX_SECTOR \
        --source NSE_INDICES --source-category OFFICIAL_INDEX_PROVIDER_FILE --version 2024-03 \
        --source-reference https://... --publication-date 2024-02-23

    python -m app.historical_data.sector_ingest --current-project-config [--symbols TCS,INFY]

File metadata and command-line flags are evidence claims only: this generic
path never runs a trusted verifier, so it can never create a
VERIFIED_POINT_IN_TIME classification. Such evidence is rejected by default
(TRUSTED_VERIFIER_ATTESTATION_REQUIRED) or, with --record-unverified, stored as
UNVERIFIED without clocks or benchmark (never replay-eligible). Verified
ingestion is only possible through ingest_evidence() with
AttestedSectorEvidence issued by a code-registered trusted verifier; none exists yet.

--current-project-config archives today's project sector configuration as
CURRENT_ONLY_UNVERIFIED, effective only from this run's observation time.

A run is all-or-nothing: every row is decided and every conflict planned
before anything is written. Nothing existing is ever modified. Each locked run
writes an immutable, checksummed receipt that also records our retrieval time
(which is never used as availability).
"""
import argparse
import csv
from datetime import date, datetime, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import sys
import uuid

from app.backtesting.models import canonical, digest, utc
from .capture_lock import ALREADY_RUNNING, ArchiveLock, CaptureLockError
from .membership import AvailabilityBasis
from .models import Reason
from .sector_archive import SectorArchive
from .sector_evidence import (SECTOR_SOURCE_SCHEMA, AttestedSectorEvidence, HistoricalSectorEvidence,
                              SectorEvidenceError, SectorEvidenceKind, SectorReason, SectorSourceCategory,
                              current_classification_records, decide, plan_revisions)
from .store import ArchiveCorruptionError, ArchiveStore, atomic_write

DEFAULT_ROOT = "storage/historical_archive"
RECEIPT_SCHEMA = "sector-ingest-receipt-v1.0"
RECEIPT_DIR = "sector_runs"
EXIT_VERIFIED, EXIT_NOT_REPLAYABLE, EXIT_REJECTED, EXIT_CORRUPT = 0, 1, 2, 3
CONFLICT_REASONS = {Reason.DUPLICATE_IDENTITY_CONFLICT, Reason.CONFLICTING_EQUAL_VERSION,
                    SectorReason.REVISION_TARGET_MISSING, SectorReason.REVISION_ORDER_INVALID,
                    SectorReason.AMBIGUOUS_HISTORICAL_SECTOR}
METADATA_KEYS = {"exchange", "scheme", "source", "source_category", "source_reference", "source_document_id",
                 "version", "published_at", "publication_date", "archive_captured_at", "provenance"}
ROW_KEYS = {"symbol", "sector_id", "sector_name", "benchmark", "valid_from", "valid_until", "revision_of"}


def _malformed(detail):
    return SectorEvidenceError(SectorReason.MALFORMED_SOURCE, detail)


def _aware(value, name):
    if isinstance(value, datetime):
        stamp = value
    else:
        try:
            stamp = datetime.fromisoformat(str(value).strip())
        except ValueError:
            raise _malformed(f"{name} must be an ISO-8601 timestamp") from None
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise _malformed(f"{name} must carry a timezone offset")
    return utc(stamp)


def _day(value, name):
    text = str(value).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise _malformed(f"{name} must be YYYY-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise _malformed(f"{name} is not a valid date") from None


def _day_or_time(value, name):
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    return _day(text, name) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else _aware(text, name)


def parse_source_file(path):
    """(raw bytes, metadata, rows) from a structured JSON or CSV sector-classification file."""
    path = Path(path)
    try:
        raw = path.read_bytes()
    except OSError:
        raise _malformed("source file unreadable") from None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _malformed("source file must be UTF-8") from None
    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            data = json.loads(text)
        except ValueError:
            raise _malformed("invalid JSON") from None
        if not isinstance(data, dict) or data.get("schema") != SECTOR_SOURCE_SCHEMA:
            raise _malformed(f"JSON must be an object with schema {SECTOR_SOURCE_SCHEMA}")
        unknown = set(data) - METADATA_KEYS - {"schema", "rows"}
        if unknown:
            raise _malformed("unknown keys: " + ",".join(sorted(unknown)))
        rows = data.get("rows")
        if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
            raise _malformed("rows must be a non-empty list of objects")
        for row in rows:
            if set(row) - ROW_KEYS:
                raise _malformed("unknown row keys: " + ",".join(sorted(set(row) - ROW_KEYS)))
        return raw, {k: v for k, v in data.items() if k in METADATA_KEYS}, rows
    if suffix == ".csv":
        table = [row for row in csv.reader(io.StringIO(text)) if any(cell.strip() for cell in row)]
        if len(table) < 2:
            raise _malformed("CSV needs a header and at least one row")
        header = [cell.strip().lower() for cell in table[0]]
        if len(set(header)) != len(header) or set(header) - ROW_KEYS or not {"symbol", "sector_id", "valid_from"} <= set(header):
            raise _malformed("CSV header must use only " + ",".join(sorted(ROW_KEYS)) + " and include symbol,sector_id,valid_from")
        rows = []
        for row in table[1:]:
            if len(row) != len(header):
                raise _malformed("CSV row width differs from header")
            rows.append({k: (v.strip() or None) for k, v in zip(header, row)})
        return raw, {}, rows
    raise _malformed("source file must be .json or .csv")


def _merge(file_meta, cli):
    meta = dict(file_meta)
    for key, value in cli.items():
        if value is None:
            continue
        if key in meta and meta[key] is not None and str(meta[key]) != str(value):
            raise _malformed(f"{key} given in file and on command line with different values")
        meta[key] = value
    return meta


def build_evidence(path, cli, *, retrieved_at):
    raw, file_meta, rows = parse_source_file(path)
    meta = _merge(file_meta, cli)
    for key in ("scheme", "source", "source_category", "version"):
        if not meta.get(key):
            raise _malformed(f"{key} is required")
    try:
        category = SectorSourceCategory(meta["source_category"])
    except ValueError:
        raise _malformed("unknown source_category") from None
    clocks = [k for k in ("published_at", "publication_date", "archive_captured_at") if meta.get(k) is not None]
    if len(clocks) > 1:
        raise _malformed("give only one of published_at, publication_date, archive_captured_at")
    if not clocks:
        available, basis = None, AvailabilityBasis.UNKNOWN
    elif clocks[0] == "published_at":
        available, basis = _aware(meta["published_at"], "published_at"), AvailabilityBasis.OFFICIAL_PUBLICATION_TIMESTAMP
    elif clocks[0] == "publication_date":
        available, basis = _day(meta["publication_date"], "publication_date"), AvailabilityBasis.OFFICIAL_PUBLICATION_DATE
    else:
        available, basis = _aware(meta["archive_captured_at"], "archive_captured_at"), AvailabilityBasis.ARCHIVE_CAPTURE_TIMESTAMP
    provenance = meta.get("provenance") or {}
    if not isinstance(provenance, dict):
        raise _malformed("provenance must be an object")
    document_hash = sha256(raw).hexdigest()
    evidence, seen = [], set()
    for row in rows:
        if not row.get("symbol") or not row.get("sector_id"):
            raise _malformed("every row needs symbol and sector_id")
        item = HistoricalSectorEvidence(
            row["symbol"], meta.get("exchange") or "NSE", meta["scheme"], row["sector_id"], meta["source"], category,
            SectorEvidenceKind.HISTORICAL_SOURCE, str(meta["version"]), retrieved_at,
            valid_from=_day_or_time(row.get("valid_from"), "valid_from"),
            valid_until=_day_or_time(row.get("valid_until"), "valid_until"),
            sector_name=row.get("sector_name") or None, benchmark=row.get("benchmark") or None,
            available_at=available, availability_basis=basis, source_reference=meta.get("source_reference"),
            source_document_id=meta.get("source_document_id") or Path(path).name,
            source_document_sha256=document_hash, revision_of=row.get("revision_of") or None, provenance=provenance)
        key = (item.symbol, item.valid_from)
        if key in seen:
            raise SectorEvidenceError(SectorReason.AMBIGUOUS_DUPLICATE_ROWS, item.symbol)
        seen.add(key)
        evidence.append(item)
    return tuple(evidence)


def _result(evidence, outcome, reason, *, snapshot=None, reasons=()):
    value = {"outcome": outcome, "reason": reason, "reasons": list(reasons)}
    if evidence is not None:
        value.update(symbol=evidence.symbol, scheme=evidence.scheme, sector_id=evidence.sector_id,
                     source=evidence.source, version=evidence.version, retrieved_at=evidence.retrieved_at.isoformat(),
                     source_document_sha256=evidence.source_document_sha256)
    if snapshot is not None:
        value.update(symbol=snapshot.symbol, scheme=snapshot.scheme, sector_id=snapshot.sector_id,
                     source=snapshot.source, version=snapshot.version,
                     verification_status=snapshot.verification_status.value,
                     valid_from=snapshot.valid_from.isoformat(),
                     valid_until=snapshot.valid_until.isoformat() if snapshot.valid_until else None,
                     available_at=snapshot.available_at.isoformat() if snapshot.available_at else None,
                     benchmark=snapshot.benchmark, content_hash=snapshot.content_hash)
    return value


def receipt_path(root, receipt):
    stamp = receipt["started_at"].replace("-", "").replace(":", "").split(".")[0].split("+")[0]
    return Path(root) / RECEIPT_DIR / f"{stamp}_{receipt['run_id']}.json"


def write_receipt(root, receipt):
    path = receipt_path(root, receipt)
    if path.exists():
        raise FileExistsError("Sector receipts are immutable")
    atomic_write(path, (canonical({"receipt_hash": digest(receipt), "receipt": receipt}) + "\n").encode("utf-8"))
    return path


def load_receipt(path):
    line = json.loads(Path(path).read_text(encoding="utf-8"))
    if digest(line.get("receipt")) != line.get("receipt_hash"):
        raise ArchiveCorruptionError("Sector receipt checksum mismatch")
    return line["receipt"]


def load_receipts(root):
    directory = Path(root) / RECEIPT_DIR
    return [load_receipt(p) for p in sorted(directory.glob("*.json"))] if directory.exists() else []


def exit_code(results):
    outcomes = {r["outcome"] for r in results}
    if not results or outcomes & {"REJECTED", "CONFLICT", "NOT_WRITTEN_BATCH_REJECTED"}:
        return EXIT_REJECTED
    if outcomes <= {"ARCHIVED_VERIFIED", "DUPLICATE_VERIFIED"}:
        return EXIT_VERIFIED
    return EXIT_NOT_REPLAYABLE


def _label(snapshot):
    return ("VERIFIED" if snapshot.is_verified else
            "CURRENT_ONLY" if snapshot.verification_status.value == "CURRENT_ONLY_UNVERIFIED" else "UNVERIFIED")


def _finish(root, receipt, results, now):
    counts = {}
    for result in results:
        counts[result["outcome"]] = counts.get(result["outcome"], 0) + 1
    code = exit_code(results)
    receipt.update(results=results, counts=dict(sorted(counts.items())), exit_code=code,
                   finished_at=datetime.now(timezone.utc).isoformat())
    receipt["receipt_path"] = receipt_path(root, receipt).relative_to(Path(root)).as_posix()
    write_receipt(root, receipt)
    return receipt, code


def ingest_evidence(root, evidence_items, *, now=None, allow_unverified=False, source_file=None, run_id=None):
    """Decide all rows, lock, verify, plan revisions, then append through SectorArchive (all-or-nothing)."""
    now = utc(now) if now is not None else datetime.now(timezone.utc)
    receipt = {"schema": RECEIPT_SCHEMA, "run_id": run_id or uuid.uuid4().hex[:16], "started_at": now.isoformat(),
               "mode": "SOURCE_EVIDENCE", "source_file": Path(source_file).name if source_file else None,
               "allow_unverified": allow_unverified}
    results, decisions = [], []
    for item in evidence_items:
        evidence = item.evidence if isinstance(item, AttestedSectorEvidence) else item
        try:
            decision = decide(item, now=now)
        except SectorEvidenceError as error:
            results.append(_result(evidence, "REJECTED", error.reason, reasons=[error.detail] if error.detail else ()))
            continue
        if (not decision.verified and evidence.evidence_kind == SectorEvidenceKind.HISTORICAL_SOURCE
                and not allow_unverified):
            blocking = [r for r in decision.reasons if r != SectorReason.BENCHMARK_UNVERIFIED]
            results.append(_result(evidence, "REJECTED", blocking[0], reasons=decision.reasons))
            continue
        decisions.append(decision)
    symbols = sorted({d.snapshot.symbol for d in decisions}) or ["NONE"]
    with ArchiveLock(root, purpose="sector-ingest:" + ",".join(symbols)[:200]):
        store = ArchiveStore(root)
        store.verify()
        archive = SectorArchive(store)
        existing = [s for symbol in sorted({d.snapshot.symbol for d in decisions}) for s in archive.snapshots(symbol)]
        by_identity = {s.identity(): s for s in existing}
        accepted, conflicts = plan_revisions(decisions, existing)
        for reason, decision in conflicts:
            results.append(_result(decision.evidence, "CONFLICT", reason, snapshot=decision.snapshot))
        for decision in list(accepted):
            prior = by_identity.get(decision.snapshot.identity())
            if prior is not None and prior.content_hash != decision.snapshot.content_hash:
                accepted.remove(decision)
                results.append(_result(decision.evidence, "CONFLICT", Reason.DUPLICATE_IDENTITY_CONFLICT,
                                       snapshot=decision.snapshot))
        if results:
            for decision in accepted:
                results.append(_result(decision.evidence, "NOT_WRITTEN_BATCH_REJECTED", None, snapshot=decision.snapshot,
                                       reasons=decision.reasons))
            return _finish(root, receipt, results, now)
        for source in sorted({d.snapshot.source for d in accepted}):
            group = [d for d in accepted if d.snapshot.source == source]
            outcome = archive.ingest([d.snapshot for d in group], source=source, now=now)
            stored = {r.content_hash for r in outcome.accepted}
            duplicate = {r.content_hash for r in outcome.duplicates}
            rejected = {(p.get("symbol"), p.get("source"), p.get("scheme"), p.get("version")): reason
                        for reason, p in outcome.rejected}
            for decision in group:
                snapshot = decision.snapshot
                if snapshot.content_hash in stored:
                    results.append(_result(decision.evidence, f"ARCHIVED_{_label(snapshot)}", None, snapshot=snapshot,
                                           reasons=decision.reasons))
                elif snapshot.content_hash in duplicate:
                    results.append(_result(decision.evidence, f"DUPLICATE_{_label(snapshot)}", None, snapshot=snapshot,
                                           reasons=decision.reasons))
                else:
                    reason = rejected.get(snapshot.identity(), Reason.INVALID_RECORD)
                    results.append(_result(decision.evidence, "CONFLICT" if reason in CONFLICT_REASONS else "REJECTED",
                                           reason, snapshot=snapshot))
        return _finish(root, receipt, results, now)


def ingest_from_provider(root, provider, symbols, **options):
    """Same fail-closed path for any HistoricalSectorProvider."""
    return ingest_evidence(root, provider.fetch(tuple(symbols)), **options)


def ingest_current_classifications(root, classifications, *, now=None, exchange="NSE", run_id=None):
    """Archive today's classifications as CURRENT_ONLY_UNVERIFIED (never historical evidence)."""
    now = utc(now) if now is not None else datetime.now(timezone.utc)
    records = current_classification_records(classifications, observed_at=now, exchange=exchange)
    receipt = {"schema": RECEIPT_SCHEMA, "run_id": run_id or uuid.uuid4().hex[:16], "started_at": now.isoformat(),
               "mode": "CURRENT_CLASSIFICATION_SNAPSHOT", "source_file": None, "allow_unverified": False}
    with ArchiveLock(root, purpose="sector-current-snapshot"):
        store = ArchiveStore(root)
        store.verify()
        archive, results = SectorArchive(store), []
        for source in sorted({r.source for r in records}):
            group = [r for r in records if r.source == source]
            outcome = archive.ingest(group, source=source, now=now)
            stored = {r.content_hash for r in outcome.accepted}
            duplicate = {r.content_hash for r in outcome.duplicates}
            for record in group:
                outcome_name = ("ARCHIVED_CURRENT_ONLY" if record.content_hash in stored else
                                "DUPLICATE_CURRENT_ONLY" if record.content_hash in duplicate else "REJECTED")
                results.append(_result(None, outcome_name, None if outcome_name != "REJECTED" else Reason.INVALID_RECORD,
                                       snapshot=record, reasons=("CURRENT_CLASSIFICATION_NOT_HISTORICAL",)))
        return _finish(root, receipt, results, now)


def project_classifications(symbols, now):
    from app.data.universe.sectors import ConfiguredSectorProvider
    provider = ConfiguredSectorProvider()
    if not symbols:
        from app.data.symbol_universe import STOCK_UNIVERSE
        symbols = sorted(STOCK_UNIVERSE)
    return [provider.classify(s, evaluation_time=now, mode="LIVE") for s in symbols]


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Ingest historical sector classifications (offline, fail-closed).")
    parser.add_argument("--archive-root", default=DEFAULT_ROOT)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--source-file", help="Structured CSV/JSON classification file (claims only)")
    mode.add_argument("--current-project-config", action="store_true",
                      help="Archive today's project sector config as CURRENT_ONLY_UNVERIFIED")
    parser.add_argument("--symbols", help="Comma-separated symbols for --current-project-config")
    parser.add_argument("--exchange")
    parser.add_argument("--scheme", help="Classification scheme, e.g. NSE_INDEX_SECTOR, GICS, CUSTOM_...")
    parser.add_argument("--source", help="Source name, e.g. NSE_INDICES")
    parser.add_argument("--source-category", choices=[c.value for c in SectorSourceCategory])
    parser.add_argument("--source-reference", help="URL or notice id of the source document")
    parser.add_argument("--source-document-id")
    parser.add_argument("--version")
    clocks = parser.add_mutually_exclusive_group()
    clocks.add_argument("--published-at", help="Official publication timestamp with offset")
    clocks.add_argument("--publication-date", help="Official publication date (available from end of that IST day)")
    clocks.add_argument("--archive-captured-at", help="Third-party archive capture timestamp (never verified)")
    parser.add_argument("--retrieved-at", help="When the source was obtained (defaults to now); never availability")
    parser.add_argument("--record-unverified", action="store_true",
                        help="Store evidence that fails verification as UNVERIFIED (never replay-eligible)")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print decisions; write nothing")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    now = datetime.now(timezone.utc)
    try:
        if args.current_project_config:
            symbols = [s.strip().upper() for s in (args.symbols or "").split(",") if s.strip()]
            receipt, code = ingest_current_classifications(args.archive_root, project_classifications(symbols, now),
                                                           now=now, exchange=args.exchange or "NSE")
            print(json.dumps(receipt, indent=2, sort_keys=True))
            return code
        cli = {"exchange": args.exchange, "scheme": args.scheme, "source": args.source,
               "source_category": args.source_category, "source_reference": args.source_reference,
               "source_document_id": args.source_document_id, "version": args.version,
               "published_at": args.published_at, "publication_date": args.publication_date,
               "archive_captured_at": args.archive_captured_at}
        retrieved = _aware(args.retrieved_at, "retrieved_at") if args.retrieved_at else now
        evidence = build_evidence(args.source_file, cli, retrieved_at=retrieved)
        if args.dry_run:
            rows = []
            for item in evidence:
                try:
                    decision = decide(item, now=now)
                    rows.append({"symbol": item.symbol, "verified": decision.verified, "reasons": list(decision.reasons),
                                 "verification_status": decision.snapshot.verification_status.value})
                except SectorEvidenceError as error:
                    rows.append({"symbol": item.symbol, "verified": False, "reasons": [error.reason]})
            print(json.dumps({"dry_run": True, "rows": rows}, indent=2, sort_keys=True))
            return EXIT_VERIFIED if rows and all(r["verified"] for r in rows) else EXIT_NOT_REPLAYABLE
        receipt, code = ingest_evidence(args.archive_root, evidence, now=now,
                                        allow_unverified=args.record_unverified, source_file=args.source_file)
        print(json.dumps(receipt, indent=2, sort_keys=True))
        return code
    except SectorEvidenceError as error:
        print(json.dumps({"outcome": "REJECTED", "reason": error.reason, "detail": error.detail,
                          "archive_written": False}, indent=2, sort_keys=True))
        return EXIT_REJECTED
    except CaptureLockError as error:
        print(json.dumps({"outcome": error.reason, "archive_written": False}, indent=2, sort_keys=True))
        return EXIT_REJECTED if error.reason == ALREADY_RUNNING else EXIT_CORRUPT
    except ArchiveCorruptionError:
        print(json.dumps({"outcome": "ARCHIVE_CORRUPTION_DETECTED", "archive_written": False}, indent=2, sort_keys=True))
        return EXIT_CORRUPT


if __name__ == "__main__":
    sys.exit(main())
