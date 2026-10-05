"""Validate, deduplicate, quarantine, append and manifest one ingestion batch."""
from dataclasses import dataclass, is_dataclass, replace
from datetime import datetime, timezone

from app.backtesting.models import plain, utc
from .manifests import ArchiveManifest, build_manifest
from .models import RECORD_CLASSES, Reason, RecordType, RecordValidationError
from .store import ArchiveStore
from .validation import find_conflict, validate


@dataclass(frozen=True)
class IngestionResult:
    manifest: ArchiveManifest
    accepted: tuple
    duplicates: tuple
    rejected: tuple

    @property
    def rejection_reasons(self):
        return tuple(reason for reason, _ in self.rejected)


def _payload(item):
    if hasattr(item, "to_dict"):
        return item.to_dict()
    if isinstance(item, dict):
        return plain(item)
    # Analyses and other computed objects are not evidence; do not persist them.
    return {"type": type(item).__name__}


def _coerce(cls, item):
    if isinstance(item, cls):
        return item
    if isinstance(item, dict):
        return cls.from_dict(item)
    if is_dataclass(item) or item is not None:
        raise RecordValidationError(Reason.NOT_ARCHIVE_RECORD, type(item).__name__)
    raise RecordValidationError(Reason.INVALID_RECORD, "None")


def ingest(store, record_type, items, *, source, now=None, limitations=()):
    """Append valid records. Rejections are quarantined with explicit reasons.

    ``now`` is the ingestion clock; it is stored as ingested_at only and never
    becomes a record's observation or availability time.
    """
    if not isinstance(store, ArchiveStore):
        raise TypeError("ArchiveStore required")
    record_type = RecordType(record_type)
    cls = RECORD_CLASSES[record_type]
    now = utc(now or datetime.now(timezone.utc))
    existing, accepted, duplicates, rejected = {}, [], [], []
    for item in items:
        try:
            record = _coerce(cls, item)
        except RecordValidationError as error:
            rejected.append((error.reason, _payload(item)))
            continue
        if record.source != source:
            rejected.append((Reason.SOURCE_MISMATCH, _payload(record)))
            continue
        if record.ingested_at is None:
            record = replace(record, ingested_at=now)
        reasons = validate(record, now)
        if reasons:
            rejected.extend((reason, _payload(record)) for reason in reasons[:1])
            continue
        key = record.partition_key
        if key not in existing:
            existing[key] = list(store.read(record_type, key))
        prior = existing[key]
        if any(p.content_hash == record.content_hash for p in prior):
            duplicates.append(record)
            continue
        conflict = find_conflict(record, prior)
        if conflict:
            rejected.append((conflict, _payload(record)))
            continue
        prior.append(record)
        accepted.append(record)
    fingerprints = store.append(accepted)
    for key in {r.partition_key for r in duplicates} - {r.partition_key for r in accepted}:
        path = store._file(record_type, key)
        fingerprints[store.relative(path)] = store.fingerprint(path)
    store.quarantine(record_type, rejected)
    manifest = build_manifest(record_type, source, accepted + duplicates, accepted=len(accepted),
        duplicates=len(duplicates), rejected=rejected, fingerprints=dict(sorted(fingerprints.items())),
        created_at=now, limitations=limitations)
    store.write_manifest(manifest)
    return IngestionResult(manifest, tuple(accepted), tuple(duplicates), tuple(rejected))
