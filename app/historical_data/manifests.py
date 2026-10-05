"""Archive manifests. Content versions ignore retrieval/ingestion time."""
from collections import Counter
from dataclasses import asdict, dataclass, fields
from datetime import datetime
import json

from app.backtesting.models import canonical, digest, plain, utc
from .models import RecordType, SCHEMA_VERSION, VerificationStatus

POINT_IN_TIME_RULE = "REPLAY_AT_T_CONSUMES_ONLY_VERIFIED_RECORDS_WITH_OBSERVED_AT_LE_AVAILABLE_AT_LE_T"
COMMON_LIMITATIONS = ("ATTESTATION_IS_A_SOURCE_CONTRACT_NOT_CRYPTOGRAPHIC_PROOF_OF_VENDOR_TRUTH",
                      "SINGLE_WRITER_STORE_NO_CONCURRENT_INGESTION_LOCK")
TYPE_LIMITATIONS = {
    RecordType.BAR: ("CURRENT_ONLY_BARS_CANNOT_AUTHORIZE_STRICT_REPLAY", "NO_AUTOMATIC_CORPORATE_ACTION_ADJUSTMENT"),
    RecordType.FUNDAMENTAL: ("REVISION_HISTORY_COMPLETENESS_NOT_INFERRED",
                             "FILING_CONTENT_RETRIEVED_AFTER_PUBLICATION_TRUSTS_IMMUTABLE_SOURCE_ARCHIVE"),
    RecordType.CORPORATE_ACTION: ("NO_PRICE_OR_EPS_REWRITE_WITHOUT_VERIFIED_RECONCILIATION",),
    RecordType.UNIVERSE: ("CURRENT_MEMBERSHIP_NEVER_BACKDATED",),
    RecordType.SECTOR: ("CURRENT_SECTOR_CONFIGURATION_NEVER_BACKDATED",),
}


@dataclass(frozen=True)
class ArchiveManifest:
    archive_id: str
    created_at: datetime
    record_type: str
    source: str
    date_range: tuple
    symbol_count: int
    record_count: int
    accepted_count: int
    duplicate_count: int
    rejected_count: int
    rejection_reasons_json: str
    schema_versions: tuple
    content_version: str
    archive_state_version: str
    file_fingerprints_json: str
    verification_counts_json: str
    verification_status: str
    point_in_time_guarantee: str
    known_limitations: tuple
    calendar_version_json: str
    code_version_json: str

    def to_dict(self):
        return plain(asdict(self))

    @classmethod
    def from_dict(cls, raw):
        raw = {f.name: raw[f.name] for f in fields(cls)}
        for name in ("date_range", "schema_versions", "known_limitations"):
            raw[name] = tuple(raw[name])
        raw["created_at"] = utc(raw["created_at"])
        return cls(**raw)

    @property
    def verification_counts(self):
        return json.loads(self.verification_counts_json)

    @property
    def rejection_reasons(self):
        return json.loads(self.rejection_reasons_json)


def content_version(records):
    return digest(sorted({r.content_hash for r in records}))


def calendar_versions(records, years):
    from app.data.calendar_service import get_calendar
    result = {}
    for exchange in sorted({r.exchange for r in records}):
        for year in years:
            try:
                value = get_calendar(exchange, year)
            except Exception:
                value = None
            result[f"{exchange}:{year}"] = digest(value) if value else "UNAVAILABLE"
    return result


def code_version():
    try:
        from app.backtesting.runner import code_identity
        return code_identity()
    except Exception:
        return {"git_commit": "UNAVAILABLE"}


def build_manifest(record_type, source, records, *, accepted, duplicates, rejected, fingerprints,
                   created_at, limitations=()):
    record_type = RecordType(record_type)
    dates = sorted(r.event_date() for r in records)
    counts = Counter(r.verification_status.value for r in records)
    verified = counts.get(VerificationStatus.VERIFIED_POINT_IN_TIME.value, 0)
    if not records:
        status, guarantee = "EMPTY", "NONE_NO_RECORDS"
    elif verified == len(records):
        status, guarantee = VerificationStatus.VERIFIED_POINT_IN_TIME.value, POINT_IN_TIME_RULE
    elif verified:
        status, guarantee = "MIXED", POINT_IN_TIME_RULE + "; UNVERIFIED_RECORDS_EXCLUDED_FROM_REPLAY"
    else:
        status, guarantee = "UNVERIFIED", "NONE_UNVERIFIED_RECORDS_CANNOT_AUTHORIZE_REPLAY"
    version = content_version(records)
    years = sorted({int(d[:4]) for d in dates})
    return ArchiveManifest(
        archive_id=f"{record_type.value}:{source}:{version[:24]}", created_at=utc(created_at),
        record_type=record_type.value, source=source,
        date_range=(dates[0], dates[-1]) if dates else (None, None),
        symbol_count=len({r.partition_key for r in records}), record_count=len(records),
        accepted_count=accepted, duplicate_count=duplicates, rejected_count=len(rejected),
        rejection_reasons_json=canonical(dict(sorted(Counter(reason for reason, _ in rejected).items()))),
        schema_versions=tuple(sorted({r.schema_version for r in records} or {SCHEMA_VERSION})),
        content_version=version, archive_state_version=digest(fingerprints),
        file_fingerprints_json=canonical(fingerprints), verification_counts_json=canonical(dict(sorted(counts.items()))),
        verification_status=status, point_in_time_guarantee=guarantee,
        known_limitations=tuple(dict.fromkeys(COMMON_LIMITATIONS + TYPE_LIMITATIONS[record_type] + tuple(limitations))),
        calendar_version_json=canonical(calendar_versions(records, years)),
        code_version_json=canonical(code_version()))
