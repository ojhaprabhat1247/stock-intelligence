"""Offline, fail-closed ingestion of corporate-action evidence files, and price-basis reconciliation.

    python -m app.historical_data.corporate_action_ingest --source-file actions.json \
        --source NSE_FILINGS --source-category OFFICIAL_EXCHANGE_FILING [--record-unverified]

    python -m app.historical_data.corporate_action_ingest --reconcile-symbol RELIANCE

File metadata, columns and flags are evidence CLAIMS. This generic path never
runs a trusted verifier, so it can never create a VERIFIED_POINT_IN_TIME
action: historical evidence is rejected by default
(TRUSTED_VERIFIER_ATTESTATION_REQUIRED) or, with --record-unverified, stored
as UNVERIFIED (never replay-eligible, never an adjustment factor). Current
provider snapshots are stored as CURRENT_ONLY_UNVERIFIED. Verified actions only
enter through ingest_evidence() with AttestedCorporateAction issued by a
code-registered verifier; none exists yet.

--reconcile-symbol derives VERIFIED_RECONCILIATION revisions only from already
verified SPLIT/BONUS terms and VERIFIED_POINT_IN_TIME archived bars; it takes
no operator claims.

Everything is validated before the archive lock is taken; the archive is
verified before mutation; nothing existing is modified; each locked run writes
an immutable checksummed receipt that also holds our retrieval time.
"""
import argparse
import csv
from datetime import date, datetime, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import uuid

from app.backtesting.models import canonical, digest, utc
from .capture_lock import ALREADY_RUNNING, ArchiveLock, CaptureLockError
from .corporate_action_evidence import (CORPORATE_ACTION_SOURCE_SCHEMA, ActionEvidenceKind, ActionSourceCategory,
                                        AttestedCorporateAction, CorporateActionError, CorporateActionEvidence,
                                        CorporateActionReason, EvidenceState, decide, plan_revisions,
                                        reconciled_revision)
from .corporate_actions import SHARE_COUNT_ACTIONS, CorporateActionLedger, details, is_reconciliation_revision
from .membership import AvailabilityBasis
from .models import Reason
from .store import ArchiveCorruptionError, ArchiveStore, atomic_write

R = CorporateActionReason
DEFAULT_ROOT = "storage/historical_archive"
RECEIPT_SCHEMA = "corporate-action-ingest-receipt-v1.0"
RECEIPT_DIR = "corporate_action_runs"
EXIT_VERIFIED, EXIT_NOT_REPLAYABLE, EXIT_REJECTED, EXIT_CORRUPT = 0, 1, 2, 3
CONFLICT_REASONS = {Reason.DUPLICATE_IDENTITY_CONFLICT, Reason.CONFLICTING_EQUAL_VERSION, Reason.INCONSISTENT_IDENTITY,
                    R.REVISION_TARGET_MISSING, R.REVISION_ORDER_INVALID, R.UNEXPLAINED_REVISION,
                    R.EFFECTIVE_HISTORY_REVISION}
METADATA_KEYS = {"source", "exchange", "source_category", "source_reference", "source_document_id", "provenance"}
ROW_KEYS = {"symbol", "action_type", "action_ref", "version", "ex_date", "record_date", "payment_date", "announced_at",
            "announcement_date", "ratio_from", "ratio_to", "cash_amount", "currency", "rights_price", "lifecycle",
            "revision_of", "prior_effect_disproved"}


def _malformed(detail):
    return CorporateActionError(R.MALFORMED_SOURCE, detail)


def _aware(value, name):
    if isinstance(value, datetime):
        stamp = value
    else:
        try:
            stamp = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except ValueError:
            raise _malformed(f"{name} must be ISO-8601") from None
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise _malformed(f"{name} must include a timezone offset")
    return utc(stamp)


def _blank(value):
    return None if value is None or (isinstance(value, str) and not value.strip()) else value


def parse_source_file(path):
    """(raw bytes, metadata, rows) from a structured JSON or CSV corporate-action file."""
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
        if not isinstance(data, dict) or data.get("schema") != CORPORATE_ACTION_SOURCE_SCHEMA:
            raise _malformed(f"JSON must be an object with schema {CORPORATE_ACTION_SOURCE_SCHEMA}")
        unknown = set(data) - METADATA_KEYS - {"schema", "actions"}
        if unknown:
            raise _malformed("unknown keys: " + ",".join(sorted(unknown)))
        rows = data.get("actions")
        if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
            raise _malformed("actions must be a non-empty list of objects")
        metadata = {k: v for k, v in data.items() if k in METADATA_KEYS}
    elif suffix == ".csv":
        reader = csv.reader(io.StringIO(text))
        lines = [row for row in reader if any(cell.strip() for cell in row)]
        if len(lines) < 2:
            raise _malformed("CSV needs a header and at least one action")
        header = [cell.strip().lower() for cell in lines[0]]
        if len(set(header)) != len(header):
            raise _malformed("duplicate CSV columns")
        rows = []
        for line in lines[1:]:
            if len(line) != len(header):
                raise _malformed("CSV row width differs from header")
            rows.append(dict(zip(header, (cell.strip() for cell in line))))
        metadata = {}
    else:
        raise _malformed("source file must be .json or .csv")
    for row in rows:
        unknown = set(row) - ROW_KEYS
        if unknown:
            raise _malformed("unknown action fields: " + ",".join(sorted(unknown)))
        for name in ("symbol", "action_type", "action_ref", "version", "ex_date"):
            if _blank(row.get(name)) is None:
                raise CorporateActionError(R.EX_DATE_REQUIRED if name == "ex_date" else R.MALFORMED_SOURCE, name)
    return raw, metadata, rows


def _merge(metadata, cli):
    merged = dict(metadata)
    for key, value in cli.items():
        if value is None:
            continue
        if key in merged and str(merged[key]) != str(value):
            raise _malformed(f"{key} differs between file and command line")
        merged[key] = value
    return merged


def build_evidence(path, cli, *, retrieved_at):
    raw, metadata, rows = parse_source_file(path)
    meta = _merge(metadata, cli)
    for name in ("source", "source_category"):
        if not meta.get(name):
            raise CorporateActionError(R.INVALID_SOURCE_PROVENANCE, name)
    try:
        category = ActionSourceCategory(str(meta["source_category"]).strip().upper())
    except ValueError:
        raise CorporateActionError(R.INVALID_SOURCE_PROVENANCE, "source_category") from None
    kind = (ActionEvidenceKind.CURRENT_SNAPSHOT if category == ActionSourceCategory.CURRENT_PROVIDER_SNAPSHOT
            else ActionEvidenceKind.HISTORICAL_SOURCE)
    provenance = meta.get("provenance") or {}
    if not isinstance(provenance, dict):
        raise _malformed("provenance must be an object")
    document_hash = sha256(raw).hexdigest()
    evidence = []
    for row in rows:
        row = {k: _blank(v) for k, v in row.items()}
        if row.get("announced_at") is not None and row.get("announcement_date") is not None:
            raise _malformed("give announced_at or announcement_date, not both")
        if row.get("announced_at") is not None:
            announced, basis = _aware(row["announced_at"], "announced_at"), AvailabilityBasis.OFFICIAL_PUBLICATION_TIMESTAMP
        elif row.get("announcement_date") is not None:
            announced = _day(row["announcement_date"])
            basis = AvailabilityBasis.OFFICIAL_PUBLICATION_DATE
        else:
            announced, basis = None, AvailabilityBasis.UNKNOWN
        evidence.append(CorporateActionEvidence(
            row["symbol"], meta.get("exchange") or "NSE", meta["source"], category, kind, str(row["action_ref"]),
            str(row["version"]), row["action_type"], row["ex_date"], retrieved_at, announced=announced,
            announcement_basis=basis, record_date=row.get("record_date"), payment_date=row.get("payment_date"),
            ratio_from=row.get("ratio_from"), ratio_to=row.get("ratio_to"), cash_amount=row.get("cash_amount"),
            currency=row.get("currency"), rights_price=row.get("rights_price"),
            lifecycle=row.get("lifecycle") or "ACTIVE", revision_of=row.get("revision_of"),
            prior_effect_disproved=_flag(row.get("prior_effect_disproved")),
            source_reference=meta.get("source_reference"),
            source_document_id=meta.get("source_document_id") or Path(path).name,
            source_document_sha256=document_hash, provenance=provenance))
    return evidence


def _flag(value):
    if value is None or isinstance(value, bool):
        return bool(value)
    text = str(value).strip().lower()
    if text not in ("true", "false"):
        raise _malformed("prior_effect_disproved must be true or false")
    return text == "true"


def _day(value):
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise _malformed("announcement_date must be YYYY-MM-DD") from None


def _result(evidence, outcome, reason, *, record=None, reasons=(), state=None):
    value = {"outcome": outcome, "reason": reason, "reasons": list(reasons)}
    if evidence is not None:
        value.update(symbol=evidence.symbol, source=evidence.source, action_key=evidence.action_key,
                     version=evidence.version, action_type=evidence.action_type, ex_date=evidence.ex_date,
                     retrieved_at=evidence.retrieved_at.isoformat(),
                     source_document_sha256=evidence.source_document_sha256)
    if record is not None:
        value.update(symbol=record.symbol, source=record.source, action_id=record.action_id,
                     action_type=record.action_type, ex_date=record.ex_date,
                     verification_status=record.verification_status.value,
                     reconciliation_status=record.reconciliation_status,
                     evidence_state=details(record).get("evidence_state"),
                     available_at=record.available_at.isoformat() if record.available_at else None,
                     content_hash=record.content_hash)
    if state is not None:
        value["evidence_state"] = state
    return value


def receipt_path(root, receipt):
    stamp = receipt["started_at"].replace("-", "").replace(":", "").split(".")[0].split("+")[0]
    return Path(root) / RECEIPT_DIR / f"{stamp}_{receipt['run_id']}.json"


def write_receipt(root, receipt):
    path = receipt_path(root, receipt)
    if path.exists():
        raise FileExistsError("Corporate-action receipts are immutable")
    atomic_write(path, (canonical({"receipt_hash": digest(receipt), "receipt": receipt}) + "\n").encode("utf-8"))
    return path


def load_receipt(path):
    line = json.loads(Path(path).read_text(encoding="utf-8"))
    if digest(line.get("receipt")) != line.get("receipt_hash"):
        raise ArchiveCorruptionError("Corporate-action receipt checksum mismatch")
    return line["receipt"]


def load_receipts(root):
    directory = Path(root) / RECEIPT_DIR
    return [load_receipt(p) for p in sorted(directory.glob("*.json"))] if directory.exists() else []


def exit_code(results):
    outcomes = {r["outcome"] for r in results}
    if not results or outcomes & {"REJECTED", "CONFLICT"}:
        return EXIT_REJECTED
    if outcomes <= {"ARCHIVED_VERIFIED", "DUPLICATE_VERIFIED", "ARCHIVED_RECONCILED", "DUPLICATE_RECONCILED"}:
        return EXIT_VERIFIED
    return EXIT_NOT_REPLAYABLE


def _label(record):
    if is_reconciliation_revision(record):
        return "RECONCILED"
    return ("VERIFIED" if record.is_verified else
            "CURRENT_ONLY" if record.verification_status.value == "CURRENT_ONLY_UNVERIFIED" else "UNVERIFIED")


def _append(ledger, records, results, existing, now, evidence_of=lambda r: None):
    for source in sorted({r.source for r in records}):
        group = [r for r in records if r.source == source]
        outcome = ledger.ingest(group, source=source, now=now)
        stored, duplicate = {r.content_hash for r in outcome.accepted}, {r.content_hash for r in outcome.duplicates}
        rejected = {(p.get("symbol"), p.get("source"), p.get("action_id")): reason for reason, p in outcome.rejected}
        for record in group:
            label = _label(record)
            if record.content_hash in stored:
                results.append(_result(evidence_of(record), f"ARCHIVED_{label}", None, record=record,
                                       reasons=record.warnings))
            elif record.content_hash in duplicate:
                results.append(_result(evidence_of(record), f"DUPLICATE_{label}", None, record=record))
            else:
                reason = rejected.get(record.identity(), Reason.INVALID_RECORD)
                results.append(_result(evidence_of(record), "CONFLICT" if reason in CONFLICT_REASONS else "REJECTED",
                                       reason, record=record))
        existing.extend(outcome.accepted)


def _finish(root, receipt, results):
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
    """Decide, lock, verify, plan revisions, append through CorporateActionLedger, write receipt."""
    now = utc(now) if now is not None else datetime.now(timezone.utc)
    receipt = {"schema": RECEIPT_SCHEMA, "mode": "INGEST", "run_id": run_id or uuid.uuid4().hex[:16],
               "started_at": now.isoformat(), "source_file": Path(source_file).name if source_file else None,
               "allow_unverified": allow_unverified}
    results, decisions = [], []
    for item in evidence_items:
        evidence = item.evidence if isinstance(item, AttestedCorporateAction) else item
        try:
            decision = decide(item, now=now)
        except CorporateActionError as error:
            results.append(_result(evidence, "REJECTED", error.reason, reasons=[error.detail] if error.detail else ()))
            continue
        if (not decision.verified and evidence.evidence_kind == ActionEvidenceKind.HISTORICAL_SOURCE
                and not allow_unverified):
            results.append(_result(evidence, "REJECTED", decision.reasons[0], reasons=decision.reasons))
            continue
        decisions.append(decision)
    symbols = sorted({d.record.symbol for d in decisions}) or ["NONE"]
    with ArchiveLock(root, purpose="corporate-action-ingest:" + ",".join(symbols)):
        store = ArchiveStore(root)
        store.verify()
        ledger = CorporateActionLedger(store)
        existing = [r for s in sorted({d.record.symbol for d in decisions}) for r in ledger.events(s)]
        accepted, conflicts = plan_revisions(decisions, existing)
        for reason, decision in conflicts:
            results.append(_result(decision.evidence, "CONFLICT", reason, record=decision.record))
        by_record = {d.record.content_hash: d.evidence for d in accepted}
        _append(ledger, [d.record for d in accepted], results, existing, now,
                evidence_of=lambda r: by_record.get(r.content_hash))
        return _finish(root, receipt, results)


def reconcile_symbol(root, symbol, *, now=None, run_id=None):
    """Create VERIFIED_RECONCILIATION revisions for verified SPLIT/BONUS terms backed by verified bars."""
    now = utc(now) if now is not None else datetime.now(timezone.utc)
    symbol = symbol.strip().upper()
    receipt = {"schema": RECEIPT_SCHEMA, "mode": "RECONCILE", "run_id": run_id or uuid.uuid4().hex[:16],
               "started_at": now.isoformat(), "symbol": symbol}
    results, candidates = [], []
    with ArchiveLock(root, purpose="corporate-action-reconcile:" + symbol):
        store = ArchiveStore(root)
        store.verify()
        ledger = CorporateActionLedger(store)
        for action in ledger.resolved_as_of(symbol, now):
            record = action.record
            if record.action_type not in SHARE_COUNT_ACTIONS or is_reconciliation_revision(record):
                continue
            if record.reconciliation_status == "VERIFIED_RECONCILIATION" or action.state == EvidenceState.CANCELLED.value:
                continue
            try:
                candidates.append(reconciled_revision(store, record, at=now))
            except CorporateActionError as error:
                results.append(_result(None, "NOT_RECONCILED", error.reason, record=record,
                                       reasons=[error.detail] if error.detail else ()))
        _append(ledger, candidates, results, [], now)
        if not results:
            results.append({"outcome": "NOTHING_TO_RECONCILE", "reason": None, "reasons": [], "symbol": symbol})
        return _finish(root, receipt, results)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Ingest corporate-action evidence (offline, fail-closed).")
    parser.add_argument("--archive-root", default=DEFAULT_ROOT)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--source-file", help="Structured .json (schema corporate-action-source-v1) or .csv file")
    mode.add_argument("--reconcile-symbol", help="Reconcile verified SPLIT/BONUS terms against verified archived bars")
    parser.add_argument("--exchange")
    parser.add_argument("--source", help="Source name, e.g. NSE_FILINGS")
    parser.add_argument("--source-category", choices=[c.value for c in ActionSourceCategory])
    parser.add_argument("--source-reference", help="URL or notice id of the source document (a claim)")
    parser.add_argument("--source-document-id")
    parser.add_argument("--retrieved-at", help="When the file was obtained (defaults to now); never availability")
    parser.add_argument("--record-unverified", action="store_true",
                        help="Store evidence that fails verification as UNVERIFIED (never replay-eligible)")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print decisions; write nothing")
    return parser.parse_args(argv)


def _print(value):
    print(json.dumps(value, indent=2, sort_keys=True))


def main(argv=None):
    args = parse_args(argv)
    now = datetime.now(timezone.utc)
    try:
        if args.reconcile_symbol:
            receipt, code = reconcile_symbol(args.archive_root, args.reconcile_symbol, now=now)
            _print(receipt)
            return code
        cli = {"source": args.source, "exchange": args.exchange, "source_category": args.source_category,
               "source_reference": args.source_reference, "source_document_id": args.source_document_id}
        retrieved = _aware(args.retrieved_at, "retrieved_at") if args.retrieved_at else now
        evidence = build_evidence(args.source_file, cli, retrieved_at=retrieved)
        if args.dry_run:
            rows = []
            for item in evidence:
                try:
                    decision = decide(item, now=now)
                    rows.append({"action_id": item.action_id, "verified": decision.verified,
                                 "evidence_state": decision.state.value, "reasons": list(decision.reasons)})
                except CorporateActionError as error:
                    rows.append({"action_id": item.action_id, "rejected": error.reason})
            _print({"dry_run": True, "actions": rows})
            return EXIT_VERIFIED if all(r.get("verified") for r in rows) else EXIT_NOT_REPLAYABLE
        receipt, code = ingest_evidence(args.archive_root, evidence, now=now,
                                        allow_unverified=args.record_unverified, source_file=args.source_file)
        _print(receipt)
        return code
    except CorporateActionError as error:
        _print({"outcome": "REJECTED", "reason": error.reason, "detail": error.detail, "archive_written": False})
        return EXIT_REJECTED
    except CaptureLockError as error:
        _print({"outcome": error.reason, "archive_written": False})
        return EXIT_REJECTED if error.reason == ALREADY_RUNNING else EXIT_CORRUPT
    except ArchiveCorruptionError:
        _print({"outcome": "ARCHIVE_CORRUPTION_DETECTED", "archive_written": False})
        return EXIT_CORRUPT


if __name__ == "__main__":
    sys.exit(main())
