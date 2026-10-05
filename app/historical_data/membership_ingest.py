"""Offline, fail-closed ingestion of dated universe-membership source files.

    python -m app.historical_data.membership_ingest --universe-id NSE_NIFTY_50 \
        --source-file notice.csv --source NSE_INDICES --source-category OFFICIAL_INDEX_CONSTITUENT_FILE \
        --source-reference https://... --version 2024-03 --effective-date 2024-03-28 \
        --publication-date 2024-02-23 --declared-count 50 --complete

File metadata and command-line flags are evidence claims only: this generic
path never runs a trusted verifier, so it can never create a
VERIFIED_POINT_IN_TIME record. Such evidence is rejected by default
(TRUSTED_VERIFIER_ATTESTATION_REQUIRED) or, with --record-unverified, stored as
UNVERIFIED (never replay-eligible). Verified ingestion is only possible through
ingest_evidence()/ingest_from_provider() with AttestedEvidence issued by a
code-registered trusted verifier; none exists yet.

Everything is validated before the archive lock is taken; nothing existing is
ever modified. Each locked run writes an immutable, checksummed receipt that
also records our own retrieval time (which is never used as availability).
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
from .membership import (MEMBERSHIP_SOURCE_SCHEMA, AttestedEvidence, AvailabilityBasis, Completeness, EffectiveBasis, EvidenceKind,
                         MembershipError, MembershipEvidence, MembershipReason, SourceCategory, decide, plan_revisions)
from .models import Reason
from .store import ArchiveCorruptionError, ArchiveStore, atomic_write
from .universe_archive import UniverseArchive

DEFAULT_ROOT = "storage/historical_archive"
RECEIPT_SCHEMA = "membership-ingest-receipt-v1.0"
RECEIPT_DIR = "membership_runs"
EXIT_VERIFIED, EXIT_NOT_REPLAYABLE, EXIT_REJECTED, EXIT_CORRUPT = 0, 1, 2, 3
CONFLICT_REASONS = {Reason.DUPLICATE_IDENTITY_CONFLICT, Reason.CONFLICTING_EQUAL_VERSION,
                    MembershipReason.CONFLICTING_SOURCE_REVISION, MembershipReason.REVISION_TARGET_MISSING,
                    MembershipReason.REVISION_ORDER_INVALID}
METADATA_KEYS = {"universe_id", "exchange", "source", "source_category", "source_reference", "source_document_id",
                 "version", "effective_date", "effective_at", "effective_basis", "published_at", "publication_date",
                 "archive_captured_at", "declared_count", "completeness", "valid_until", "revision_of",
                 "nominal_size_exception", "delisted_symbols", "provenance"}


def _malformed(detail):
    return MembershipError(MembershipReason.MALFORMED_SOURCE, detail)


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
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise _malformed(f"{name} must be YYYY-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise _malformed(f"{name} is not a valid date") from None


def parse_source_file(path):
    """(raw bytes, metadata, symbols, delisted) from a structured JSON or CSV membership file."""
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
        if not isinstance(data, dict) or data.get("schema") != MEMBERSHIP_SOURCE_SCHEMA:
            raise _malformed(f"JSON must be an object with schema {MEMBERSHIP_SOURCE_SCHEMA}")
        unknown = set(data) - METADATA_KEYS - {"schema", "symbols"}
        if unknown:
            raise _malformed("unknown keys: " + ",".join(sorted(unknown)))
        symbols = data.get("symbols")
        if not isinstance(symbols, list) or not symbols:
            raise _malformed("symbols must be a non-empty list")
        metadata = {k: v for k, v in data.items() if k in METADATA_KEYS}
        delisted = metadata.pop("delisted_symbols", []) or []
        if not isinstance(delisted, list):
            raise _malformed("delisted_symbols must be a list")
        return raw, metadata, symbols, delisted
    if suffix == ".csv":
        reader = csv.reader(io.StringIO(text))
        rows = [row for row in reader if any(cell.strip() for cell in row)]
        if len(rows) < 2:
            raise _malformed("CSV needs a header and at least one member")
        header = [cell.strip().lower() for cell in rows[0]]
        if header.count("symbol") != 1:
            raise _malformed("CSV header must contain exactly one Symbol column")
        index, status = header.index("symbol"), header.index("status") if "status" in header else None
        symbols, delisted = [], []
        for row in rows[1:]:
            if len(row) != len(header):
                raise _malformed("CSV row width differs from header")
            symbols.append(row[index])
            if status is not None and row[status].strip().upper() == "DELISTED":
                delisted.append(row[index])
        return raw, {}, symbols, delisted
    raise _malformed("source file must be .json or .csv")


def _merge(metadata, cli):
    merged = dict(metadata)
    for key, value in cli.items():
        if value is None:
            continue
        if key in merged and merged[key] != value and str(merged[key]) != str(value):
            raise _malformed(f"{key} differs between file and command line")
        merged[key] = value
    return merged


def build_evidence(path, cli, *, retrieved_at):
    raw, metadata, symbols, delisted = parse_source_file(path)
    meta = _merge(metadata, cli)
    for name in ("universe_id", "source", "version", "source_category"):
        if not meta.get(name):
            raise MembershipError(MembershipReason.INVALID_SOURCE_PROVENANCE, name)
    try:
        category = SourceCategory(str(meta["source_category"]).strip().upper())
    except ValueError:
        raise MembershipError(MembershipReason.INVALID_SOURCE_PROVENANCE, "source_category") from None
    kind = {SourceCategory.CURRENT_PROVIDER_SNAPSHOT: EvidenceKind.CURRENT_SNAPSHOT,
            SourceCategory.CUSTOM_DEFINITION: EvidenceKind.CUSTOM_DEFINITION}.get(category, EvidenceKind.HISTORICAL_SOURCE)
    if meta.get("effective_at") is not None and meta.get("effective_date") is not None:
        raise _malformed("give effective_at or effective_date, not both")
    effective = (_aware(meta["effective_at"], "effective_at") if meta.get("effective_at") is not None
                 else _day(meta["effective_date"], "effective_date") if meta.get("effective_date") is not None else None)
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
    if meta.get("effective_basis"):
        effective_basis = meta["effective_basis"]
    elif category in (SourceCategory.OFFICIAL_INDEX_CONSTITUENT_FILE, SourceCategory.OFFICIAL_EXCHANGE_SECURITIES_FILE) and effective is not None:
        effective_basis = EffectiveBasis.OFFICIAL_EFFECTIVE_DATE
    elif category == SourceCategory.ARCHIVED_OFFICIAL_FILE_CAPTURE:
        effective_basis = EffectiveBasis.IN_EFFECT_AT_OBSERVATION
    else:
        effective_basis = EffectiveBasis.UNKNOWN
    declared = meta.get("declared_count")
    if declared is not None and not isinstance(declared, int):
        raise _malformed("declared_count must be an integer")
    valid_until = meta.get("valid_until")
    provenance = meta.get("provenance") or {}
    if not isinstance(provenance, dict):
        raise _malformed("provenance must be an object")
    return MembershipEvidence(
        meta["universe_id"], meta.get("exchange") or "NSE", meta["source"], category, kind, str(meta["version"]),
        tuple(symbols), effective, effective_basis, available, basis, retrieved_at,
        completeness=meta.get("completeness") or Completeness.UNKNOWN, declared_count=declared,
        source_reference=meta.get("source_reference"), source_document_id=meta.get("source_document_id") or Path(path).name,
        source_document_sha256=sha256(raw).hexdigest(), delisted_symbols=tuple(delisted),
        valid_until=_aware(valid_until, "valid_until") if valid_until is not None else None,
        revision_of=meta.get("revision_of"), nominal_size_exception=meta.get("nominal_size_exception"),
        provenance=provenance)


def _result(evidence, outcome, reason, *, snapshot=None, reasons=(), changes=None):
    value = {"outcome": outcome, "reason": reason, "reasons": list(reasons)}
    if evidence is not None:
        value.update(universe_id=evidence.universe_id, source=evidence.source, version=evidence.version,
                     symbol_count=len(evidence.symbols), retrieved_at=evidence.retrieved_at.isoformat(),
                     source_document_sha256=evidence.source_document_sha256)
    if snapshot is not None:
        value.update(verification_status=snapshot.verification_status.value,
                     survivorship_status=snapshot.survivorship_status.value,
                     membership_as_of=snapshot.membership_as_of.isoformat(),
                     available_at=snapshot.available_at.isoformat() if snapshot.available_at else None,
                     content_hash=snapshot.content_hash)
    if changes is not None:
        value["changes_vs_previous_verified"] = changes
    return value


def _changes(snapshot, existing):
    earlier = [s for s in existing if s.is_verified and s.universe_id == snapshot.universe_id
               and s.membership_as_of < snapshot.membership_as_of]
    if not snapshot.is_verified or not earlier:
        return None
    previous = max(earlier, key=lambda s: (s.membership_as_of, s.available_at))
    return {"previous_version": previous.version, "added": sorted(set(snapshot.symbols) - set(previous.symbols)),
            "removed": sorted(set(previous.symbols) - set(snapshot.symbols))}


def receipt_path(root, receipt):
    stamp = receipt["started_at"].replace("-", "").replace(":", "").split(".")[0].split("+")[0]
    return Path(root) / RECEIPT_DIR / f"{stamp}_{receipt['run_id']}.json"


def write_receipt(root, receipt):
    path = receipt_path(root, receipt)
    if path.exists():
        raise FileExistsError("Membership receipts are immutable")
    atomic_write(path, (canonical({"receipt_hash": digest(receipt), "receipt": receipt}) + "\n").encode("utf-8"))
    return path


def load_receipt(path):
    line = json.loads(Path(path).read_text(encoding="utf-8"))
    if digest(line.get("receipt")) != line.get("receipt_hash"):
        raise ArchiveCorruptionError("Membership receipt checksum mismatch")
    return line["receipt"]


def load_receipts(root):
    directory = Path(root) / RECEIPT_DIR
    return [load_receipt(p) for p in sorted(directory.glob("*.json"))] if directory.exists() else []


def exit_code(results):
    outcomes = {r["outcome"] for r in results}
    if not results or outcomes & {"REJECTED", "CONFLICT"}:
        return EXIT_REJECTED
    if outcomes <= {"ARCHIVED_VERIFIED", "DUPLICATE_VERIFIED"}:
        return EXIT_VERIFIED
    return EXIT_NOT_REPLAYABLE


def ingest_evidence(root, evidence_items, *, now=None, allow_unverified=False, source_file=None, run_id=None,
                    pre_rejected=()):
    """Decide, lock, verify, plan revisions, append through UniverseArchive, write receipt."""
    now = utc(now) if now is not None else datetime.now(timezone.utc)
    receipt = {"schema": RECEIPT_SCHEMA, "run_id": run_id or uuid.uuid4().hex[:16], "started_at": now.isoformat(),
               "source_file": Path(source_file).name if source_file else None, "allow_unverified": allow_unverified}
    results, decisions = list(pre_rejected), []
    for item in evidence_items:
        evidence = item.evidence if isinstance(item, AttestedEvidence) else item
        try:
            decision = decide(item, now=now)
        except MembershipError as error:
            results.append(_result(evidence, "REJECTED", error.reason, reasons=[error.detail] if error.detail else ()))
            continue
        if (not decision.verified and evidence.evidence_kind == EvidenceKind.HISTORICAL_SOURCE
                and not allow_unverified):
            results.append(_result(evidence, "REJECTED", decision.reasons[0], reasons=decision.reasons))
            continue
        decisions.append(decision)
    universes = sorted({d.snapshot.universe_id for d in decisions}) or ["NONE"]
    with ArchiveLock(root, purpose="membership-ingest:" + ",".join(universes)):
        store = ArchiveStore(root)
        store.verify()
        archive = UniverseArchive(store)
        existing = [s for uid in sorted({d.snapshot.universe_id for d in decisions}) for s in archive.snapshots(uid)]
        accepted, conflicts = plan_revisions(decisions, existing)
        for reason, decision in conflicts:
            results.append(_result(decision.evidence, "CONFLICT", reason, snapshot=decision.snapshot))
        for source in sorted({d.snapshot.source for d in accepted}):
            group = [d for d in accepted if d.snapshot.source == source]
            outcome = archive.ingest([d.snapshot for d in group], source=source, now=now)
            stored = {r.content_hash for r in outcome.accepted}
            duplicate = {r.content_hash for r in outcome.duplicates}
            rejected = {(p.get("universe_id"), p.get("source"), p.get("version")): reason for reason, p in outcome.rejected}
            pool = existing + list(outcome.accepted)
            for decision in group:
                snapshot = decision.snapshot
                label = ("VERIFIED" if snapshot.is_verified else
                         "CURRENT_ONLY" if snapshot.verification_status.value == "CURRENT_ONLY_UNVERIFIED" else "UNVERIFIED")
                if snapshot.content_hash in stored:
                    results.append(_result(decision.evidence, f"ARCHIVED_{label}", None, snapshot=snapshot,
                                           reasons=decision.reasons, changes=_changes(snapshot, pool)))
                elif snapshot.content_hash in duplicate:
                    results.append(_result(decision.evidence, f"DUPLICATE_{label}", None, snapshot=snapshot,
                                           reasons=decision.reasons))
                else:
                    reason = rejected.get(snapshot.identity(), Reason.INVALID_RECORD)
                    results.append(_result(decision.evidence, "CONFLICT" if reason in CONFLICT_REASONS else "REJECTED",
                                           reason, snapshot=snapshot))
            existing.extend(outcome.accepted)
        counts = {}
        for result in results:
            counts[result["outcome"]] = counts.get(result["outcome"], 0) + 1
        code = exit_code(results)
        receipt.update(results=results, counts=dict(sorted(counts.items())), exit_code=code,
                       finished_at=datetime.now(timezone.utc).isoformat())
        receipt["receipt_path"] = receipt_path(root, receipt).relative_to(Path(root)).as_posix()
        write_receipt(root, receipt)
    return receipt, code


def ingest_from_provider(root, provider, universe_id, **options):
    """Same fail-closed path for any HistoricalMembershipProvider."""
    return ingest_evidence(root, provider.fetch(universe_id), **options)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Ingest a dated universe-membership source file (offline, fail-closed).")
    parser.add_argument("--archive-root", default=DEFAULT_ROOT)
    parser.add_argument("--source-file", required=True)
    parser.add_argument("--universe-id")
    parser.add_argument("--exchange")
    parser.add_argument("--source", help="Source name, e.g. NSE_INDICES")
    parser.add_argument("--source-category", choices=[c.value for c in SourceCategory])
    parser.add_argument("--source-reference", help="URL or notice id of the source document")
    parser.add_argument("--source-document-id")
    parser.add_argument("--version")
    effective = parser.add_mutually_exclusive_group()
    effective.add_argument("--effective-date", help="YYYY-MM-DD; membership effective from the start of that IST day")
    effective.add_argument("--effective-at", help="ISO-8601 timestamp with offset")
    clocks = parser.add_mutually_exclusive_group()
    clocks.add_argument("--published-at", help="Official publication timestamp with offset")
    clocks.add_argument("--publication-date", help="Official publication date (available from end of that IST day)")
    clocks.add_argument("--archive-captured-at", help="Third-party archive capture timestamp (never verified)")
    parser.add_argument("--declared-count", type=int)
    parser.add_argument("--complete", action="store_true", help="Source states the list is the complete membership")
    parser.add_argument("--valid-until")
    parser.add_argument("--revision-of", help="Version this source explicitly revises")
    parser.add_argument("--retrieved-at", help="When the source was obtained (defaults to now); never availability")
    parser.add_argument("--record-unverified", action="store_true",
                        help="Store evidence that fails verification as UNVERIFIED (never replay-eligible)")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print the decision; write nothing")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    now = datetime.now(timezone.utc)
    cli = {"universe_id": args.universe_id, "exchange": args.exchange, "source": args.source,
           "source_category": args.source_category, "source_reference": args.source_reference,
           "source_document_id": args.source_document_id, "version": args.version,
           "effective_date": args.effective_date, "effective_at": args.effective_at,
           "published_at": args.published_at, "publication_date": args.publication_date,
           "archive_captured_at": args.archive_captured_at, "declared_count": args.declared_count,
           "completeness": Completeness.COMPLETE.value if args.complete else None,
           "valid_until": args.valid_until, "revision_of": args.revision_of}
    try:
        retrieved = _aware(args.retrieved_at, "retrieved_at") if args.retrieved_at else now
        evidence = build_evidence(args.source_file, cli, retrieved_at=retrieved)
        if args.dry_run:
            decision = decide(evidence, now=now)
            print(json.dumps({"dry_run": True, "verified": decision.verified, "reasons": list(decision.reasons),
                              "verification_status": decision.snapshot.verification_status.value,
                              "symbol_count": len(evidence.symbols)}, indent=2, sort_keys=True))
            return EXIT_VERIFIED if decision.verified else EXIT_NOT_REPLAYABLE
        receipt, code = ingest_evidence(args.archive_root, [evidence], now=now,
                                        allow_unverified=args.record_unverified, source_file=args.source_file)
        print(json.dumps(receipt, indent=2, sort_keys=True))
        return code
    except MembershipError as error:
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
