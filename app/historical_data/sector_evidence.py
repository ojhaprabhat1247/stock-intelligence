"""Historical sector classification evidence and its trust boundary.

A HistoricalSectorProvider returns HistoricalSectorEvidence: claims. Only a
code-registered TrustedSectorVerifier, reading the source document itself, can
issue a TrustedSectorAttestation, and only an attestation that independently
establishes symbol, scheme, sector, effective start, end (when claimed),
publication availability and source identity/hash can produce a
VERIFIED_POINT_IN_TIME HistoricalSectorSnapshot. The production verifier
registry is intentionally empty: no defensible historical sector source with
authenticated publication dates has been implemented yet.

Clocks: valid_from is the effective start (a bare date means 00:00 IST);
available_at is the earliest attested public availability (a bare publication
date means the end of that IST day); retrieved_at is our download time and is
kept only in run receipts; ingested_at is the archive write time. None of
these is ever derived from another.
"""
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import Enum
from hashlib import sha256
import re
from typing import Protocol
from zoneinfo import ZoneInfo

from app.backtesting.models import utc
from .membership import AvailabilityBasis, MembershipError, effective_start, publication_available_at
from .models import SYMBOL_PATTERN, HistoricalSectorSnapshot, RecordValidationError, VerificationStatus
from .sector_archive import AMBIGUOUS_SECTOR, classification_key, revises, snapshot_from_current_classification, succeeds

SECTOR_SOURCE_SCHEMA = "historical-sector-source-v1"
VERIFICATION_BASIS = "TRUSTED_SOURCE_VERIFIER_ATTESTED_SECTOR_CLASSIFICATION"
SECTOR_ID_PATTERN = re.compile(r"[A-Z0-9][A-Z0-9_&-]{0,63}")
SCHEME_PATTERN = re.compile(r"[A-Z][A-Z0-9_]{1,63}")
CUSTOM_PREFIX = "CUSTOM_"
PROJECT_SCHEME = "PROJECT_SECTOR_CONFIG"
# Explicit, isolated classification schemes. Value: can a trusted source verify history under it?
SCHEMES = {
    "NSE_INDEX_SECTOR": True,
    "NSE_INDUSTRY_CLASSIFICATION": True,
    "BSE_SECTOR": True,
    "GICS": True,
    "NIC": True,
    PROJECT_SCHEME: False,
}
OFFICIAL_PUBLICATION_BASES = {AvailabilityBasis.OFFICIAL_PUBLICATION_TIMESTAMP, AvailabilityBasis.OFFICIAL_PUBLICATION_DATE}


class SectorReason:
    MALFORMED_SOURCE = "MALFORMED_SECTOR_SOURCE"
    UNKNOWN_SCHEME = "UNKNOWN_SECTOR_SCHEME"
    INVALID_SOURCE_PROVENANCE = "INVALID_SOURCE_PROVENANCE"
    MISSING_VALID_FROM = "MISSING_VALID_FROM"
    INVALID_VALIDITY = "INVALID_VALIDITY_INTERVAL"
    FUTURE_DATED = "FUTURE_DATED_SECTOR_EVIDENCE"
    CURRENT_SNAPSHOT_BACKDATED = "CURRENT_SNAPSHOT_BACKDATED"
    CURRENT_SOURCE_NOT_HISTORICAL = "CURRENT_SOURCE_NOT_HISTORICAL"
    CURRENT_CLASSIFICATION_NOT_HISTORICAL = "CURRENT_CLASSIFICATION_NOT_HISTORICAL"
    AMBIGUOUS_DUPLICATE_ROWS = "AMBIGUOUS_DUPLICATE_ROWS"
    SOURCE_NOT_OFFICIAL_HISTORICAL = "SOURCE_NOT_OFFICIAL_HISTORICAL"
    SCHEME_NOT_VERIFIABLE = "SCHEME_NOT_VERIFIABLE"
    PUBLICATION_AVAILABILITY_UNVERIFIED = "PUBLICATION_AVAILABILITY_UNVERIFIED"
    PUBLISHED_AFTER_RETRIEVAL = "PUBLISHED_AFTER_RETRIEVAL"
    VALID_FROM_UNVERIFIED = "VALID_FROM_UNVERIFIED"
    VALID_UNTIL_UNVERIFIED = "VALID_UNTIL_UNVERIFIED"
    BENCHMARK_UNVERIFIED = "BENCHMARK_UNVERIFIED"
    TRUSTED_VERIFIER_ATTESTATION_REQUIRED = "TRUSTED_VERIFIER_ATTESTATION_REQUIRED"
    UNTRUSTED_VERIFIER = "UNTRUSTED_VERIFIER"
    UNTRUSTED_ATTESTATION = "UNTRUSTED_ATTESTATION"
    ATTESTATION_MISMATCH = "ATTESTATION_MISMATCH"
    REVISION_TARGET_MISSING = "REVISION_TARGET_MISSING"
    REVISION_ORDER_INVALID = "REVISION_ORDER_INVALID"
    AMBIGUOUS_HISTORICAL_SECTOR = AMBIGUOUS_SECTOR


R = SectorReason
# Reasons that do not block verification of the classification itself.
NON_BLOCKING = {R.BENCHMARK_UNVERIFIED}


class SectorEvidenceError(ValueError):
    def __init__(self, reason, detail=""):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


class SectorSourceCategory(str, Enum):
    OFFICIAL_INDEX_PROVIDER_FILE = "OFFICIAL_INDEX_PROVIDER_FILE"
    OFFICIAL_EXCHANGE_CLASSIFICATION_FILE = "OFFICIAL_EXCHANGE_CLASSIFICATION_FILE"
    ARCHIVED_OFFICIAL_FILE_CAPTURE = "ARCHIVED_OFFICIAL_FILE_CAPTURE"
    THIRD_PARTY_DATASET = "THIRD_PARTY_DATASET"
    USER_SUPPLIED = "USER_SUPPLIED"
    CURRENT_PROVIDER_SNAPSHOT = "CURRENT_PROVIDER_SNAPSHOT"
    PROJECT_CONFIG = "PROJECT_CONFIG"


OFFICIAL_CATEGORIES = {SectorSourceCategory.OFFICIAL_INDEX_PROVIDER_FILE,
                       SectorSourceCategory.OFFICIAL_EXCHANGE_CLASSIFICATION_FILE}
CURRENT_CATEGORIES = {SectorSourceCategory.CURRENT_PROVIDER_SNAPSHOT, SectorSourceCategory.PROJECT_CONFIG}


class SectorEvidenceKind(str, Enum):
    HISTORICAL_SOURCE = "HISTORICAL_SOURCE"
    CURRENT_SNAPSHOT = "CURRENT_SNAPSHOT"


def normalize_scheme(value):
    scheme = str(value or "").strip().upper()
    if not SCHEME_PATTERN.fullmatch(scheme) or (scheme not in SCHEMES and not scheme.startswith(CUSTOM_PREFIX)):
        raise SectorEvidenceError(R.UNKNOWN_SCHEME, scheme)
    return scheme


def scheme_verifiable(scheme):
    return SCHEMES.get(scheme, False)


def _clean(value, pattern, name):
    text = str(value or "").strip().upper()
    if not pattern.fullmatch(text):
        raise SectorEvidenceError(R.MALFORMED_SOURCE, name)
    return text


@dataclass(frozen=True)
class HistoricalSectorEvidence:
    """What a HistoricalSectorProvider returns. Claims, not yet a verdict."""
    symbol: str
    exchange: str
    scheme: str
    sector_id: str
    source: str
    source_category: SectorSourceCategory
    evidence_kind: SectorEvidenceKind
    version: str
    retrieved_at: datetime
    valid_from: datetime | date | None = None
    valid_until: datetime | date | None = None
    sector_name: str | None = None
    benchmark: str | None = None
    available_at: datetime | date | None = None
    availability_basis: AvailabilityBasis = AvailabilityBasis.UNKNOWN
    source_reference: str | None = None
    source_document_id: str | None = None
    source_document_sha256: str | None = None
    revision_of: str | None = None
    provenance: dict = field(default_factory=dict)

    def __post_init__(self):
        put = lambda name, value: object.__setattr__(self, name, value)
        try:
            for name, cls in (("source_category", SectorSourceCategory), ("evidence_kind", SectorEvidenceKind),
                              ("availability_basis", AvailabilityBasis)):
                put(name, cls(getattr(self, name)))
        except ValueError as error:
            raise SectorEvidenceError(R.MALFORMED_SOURCE, str(error)) from None
        put("symbol", _clean(self.symbol, SYMBOL_PATTERN, "symbol"))
        put("sector_id", _clean(self.sector_id, SECTOR_ID_PATTERN, "sector_id"))
        put("scheme", normalize_scheme(self.scheme))
        if self.sector_id == "UNKNOWN":
            raise SectorEvidenceError(R.MALFORMED_SOURCE, "UNKNOWN is absence of evidence, not a sector")
        if self.benchmark is not None:
            put("benchmark", _clean(self.benchmark, SYMBOL_PATTERN, "benchmark"))
        for name in ("exchange", "source", "version"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise SectorEvidenceError(R.INVALID_SOURCE_PROVENANCE, name)
            put(name, value.strip().upper() if name == "exchange" else value.strip())
        for name in ("sector_name", "revision_of", "source_reference", "source_document_id", "source_document_sha256"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise SectorEvidenceError(R.MALFORMED_SOURCE, name)
            put(name, value.strip() if value is not None else None)
        if self.retrieved_at is None:
            raise SectorEvidenceError(R.INVALID_SOURCE_PROVENANCE, "retrieved_at")
        try:
            put("retrieved_at", utc(self.retrieved_at))
            put("valid_from", effective_start(self.valid_from))
            put("valid_until", effective_start(self.valid_until))
            put("available_at", publication_available_at(self.available_at, self.availability_basis))
        except MembershipError as error:
            raise SectorEvidenceError(R.PUBLICATION_AVAILABILITY_UNVERIFIED, error.detail) from None
        except (TypeError, ValueError, AttributeError):
            raise SectorEvidenceError(R.MALFORMED_SOURCE, "timestamp") from None
        if not isinstance(self.provenance, dict):
            raise SectorEvidenceError(R.MALFORMED_SOURCE, "provenance")


@dataclass(frozen=True)
class TrustedSectorAttestation:
    """Facts a trusted source-specific verifier derived from the source document.

    valid_from / valid_until / available_at / benchmark are None when the
    verifier could not establish them (benchmark: or the source defines none).
    """
    verifier: str
    verifier_version: str
    source_type: str
    symbol: str
    exchange: str
    scheme: str
    sector_id: str
    sector_name: str | None
    benchmark: str | None
    source: str
    version: str
    source_document_sha256: str
    valid_from: datetime | None
    valid_until: datetime | None
    available_at: datetime | None
    revision_of: str | None
    basis: str


@dataclass(frozen=True)
class AttestedSectorEvidence:
    evidence: HistoricalSectorEvidence
    attestation: TrustedSectorAttestation


class TrustedSectorVerifier(Protocol):
    """Source-specific verifier, e.g. a parser for an official dated classification notice.

    attest() must derive every returned field from ``document`` (and the
    verifier's own authoritative lookups), never from the evidence claims, and
    return None when it cannot independently establish them.
    """
    name: str
    version: str

    def attest(self, evidence: HistoricalSectorEvidence, document: bytes) -> dict | None: ...


class HistoricalSectorProvider(Protocol):
    name: str

    def fetch(self, symbols: tuple) -> tuple: ...


# Code-registered only. Intentionally empty: no source-specific verifier exists yet.
TRUSTED_VERIFIERS = {}
_ISSUED_ATTESTATIONS = set()


def register_trusted_verifier(verifier):
    TRUSTED_VERIFIERS[verifier.name] = verifier


def unregister_trusted_verifier(name):
    TRUSTED_VERIFIERS.pop(name, None)


def attest(verifier_name, evidence, document):
    """Run a registered verifier on the source document. Returns AttestedSectorEvidence, or the bare evidence."""
    verifier = TRUSTED_VERIFIERS.get(verifier_name)
    if verifier is None:
        raise SectorEvidenceError(R.UNTRUSTED_VERIFIER, str(verifier_name))
    if not isinstance(document, (bytes, bytearray)):
        raise SectorEvidenceError(R.INVALID_SOURCE_PROVENANCE, "document bytes required")
    facts = verifier.attest(evidence, bytes(document))
    if not facts:
        return evidence
    try:
        start = lambda key: effective_start(_fact_time(facts.get(key)))
        optional = lambda key: None if facts.get(key) is None else str(facts[key]).strip()
        basis = AvailabilityBasis(facts.get("availability_basis", AvailabilityBasis.OFFICIAL_PUBLICATION_TIMESTAMP))
        available = facts.get("available_at")
        attestation = TrustedSectorAttestation(
            verifier.name, str(verifier.version), str(facts["source_type"]),
            _clean(facts["symbol"], SYMBOL_PATTERN, "symbol"), str(facts["exchange"]).strip().upper(),
            normalize_scheme(facts["scheme"]), _clean(facts["sector_id"], SECTOR_ID_PATTERN, "sector_id"),
            optional("sector_name"),
            None if facts.get("benchmark") is None else _clean(facts["benchmark"], SYMBOL_PATTERN, "benchmark"),
            str(facts["source"]), str(facts["version"]), sha256(bytes(document)).hexdigest(),
            start("valid_from"), start("valid_until"),
            None if available is None or basis not in OFFICIAL_PUBLICATION_BASES
            else publication_available_at(_fact_time(available), basis),
            optional("revision_of"), str(facts["basis"]))
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        if isinstance(error, SectorEvidenceError) and error.reason == R.UNKNOWN_SCHEME:
            raise SectorEvidenceError(R.ATTESTATION_MISMATCH, "verifier returned unknown scheme") from None
        raise SectorEvidenceError(R.ATTESTATION_MISMATCH, "verifier returned malformed facts") from None
    _ISSUED_ATTESTATIONS.add(attestation)
    return AttestedSectorEvidence(evidence, attestation)


def _fact_time(value):
    if value is None or isinstance(value, (date, datetime)):
        return value
    text = str(value).strip()
    return date.fromisoformat(text) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) else datetime.fromisoformat(text)


def _attestation_reasons(evidence, attestation):
    if attestation is None:
        return [R.TRUSTED_VERIFIER_ATTESTATION_REQUIRED]
    if attestation.verifier not in TRUSTED_VERIFIERS or attestation not in _ISSUED_ATTESTATIONS:
        return [R.UNTRUSTED_ATTESTATION]
    reasons = []
    claims = (evidence.symbol, evidence.exchange, evidence.scheme, evidence.sector_id, evidence.source,
              evidence.version, evidence.source_document_sha256, evidence.revision_of)
    facts = (attestation.symbol, attestation.exchange, attestation.scheme, attestation.sector_id, attestation.source,
             attestation.version, attestation.source_document_sha256, attestation.revision_of)
    if claims != facts or (attestation.sector_name is not None and evidence.sector_name is not None
                           and attestation.sector_name != evidence.sector_name):
        reasons.append(R.ATTESTATION_MISMATCH)
    for name, missing in (("valid_from", R.VALID_FROM_UNVERIFIED), ("available_at", R.PUBLICATION_AVAILABILITY_UNVERIFIED)):
        fact = getattr(attestation, name)
        if fact is None:
            reasons.append(missing)
        elif fact != getattr(evidence, name):
            reasons.append(R.ATTESTATION_MISMATCH)
    if attestation.valid_until is not None and attestation.valid_until != evidence.valid_until:
        reasons.append(R.ATTESTATION_MISMATCH)
    elif attestation.valid_until is None and evidence.valid_until is not None:
        reasons.append(R.VALID_UNTIL_UNVERIFIED)
    if attestation.benchmark is not None and attestation.benchmark != evidence.benchmark:
        reasons.append(R.ATTESTATION_MISMATCH)
    elif attestation.benchmark is None and evidence.benchmark is not None:
        reasons.append(R.BENCHMARK_UNVERIFIED)
    return reasons


@dataclass(frozen=True)
class SectorDecision:
    snapshot: HistoricalSectorSnapshot
    verified: bool
    reasons: tuple
    evidence: HistoricalSectorEvidence


def _hard_checks(evidence, now):
    current = evidence.evidence_kind == SectorEvidenceKind.CURRENT_SNAPSHOT
    if current:
        if evidence.source_category not in CURRENT_CATEGORIES:
            raise SectorEvidenceError(R.MALFORMED_SOURCE, "current snapshots must use a current category")
        if any(t is not None and t < evidence.retrieved_at for t in (evidence.valid_from, evidence.available_at)):
            raise SectorEvidenceError(R.CURRENT_SNAPSHOT_BACKDATED)
    else:
        if evidence.source_category in CURRENT_CATEGORIES or evidence.scheme == PROJECT_SCHEME:
            raise SectorEvidenceError(R.CURRENT_SOURCE_NOT_HISTORICAL, evidence.source_category.value)
        if evidence.valid_from is None:
            raise SectorEvidenceError(R.MISSING_VALID_FROM)
        if not (evidence.source_reference and evidence.source_document_sha256
                and re.fullmatch(r"[0-9a-f]{64}", evidence.source_document_sha256)):
            raise SectorEvidenceError(R.INVALID_SOURCE_PROVENANCE, "source_reference/source_document_sha256")
    if any(t is not None and t > now for t in (evidence.retrieved_at, evidence.available_at)):
        raise SectorEvidenceError(R.FUTURE_DATED)
    if evidence.valid_until is not None and evidence.valid_from is not None and evidence.valid_until <= evidence.valid_from:
        raise SectorEvidenceError(R.INVALID_VALIDITY)


def _soft_reasons(evidence):
    reasons = []
    if evidence.source_category not in OFFICIAL_CATEGORIES:
        reasons.append(R.SOURCE_NOT_OFFICIAL_HISTORICAL)
    if not scheme_verifiable(evidence.scheme):
        reasons.append(R.SCHEME_NOT_VERIFIABLE)
    if evidence.availability_basis not in OFFICIAL_PUBLICATION_BASES or evidence.available_at is None:
        reasons.append(R.PUBLICATION_AVAILABILITY_UNVERIFIED)
    elif evidence.available_at > evidence.retrieved_at:
        reasons.append(R.PUBLISHED_AFTER_RETRIEVAL)
    return reasons


def _provenance(evidence, extra):
    value = {"evidence_kind": evidence.evidence_kind.value, "source_category": evidence.source_category.value,
             "source_reference": evidence.source_reference, "source_document_id": evidence.source_document_id,
             "source_document_sha256": evidence.source_document_sha256,
             "availability_basis": evidence.availability_basis.value, "revision_of": evidence.revision_of,
             "claimed_benchmark": evidence.benchmark, "source_provenance": evidence.provenance}
    value.update(extra)
    return value


def decide(evidence, *, now=None, attestation=None):
    """Convert evidence into a HistoricalSectorSnapshot. Hard failures raise SectorEvidenceError.

    Verification needs an attestation issued by a code-registered trusted verifier; claims alone never verify.
    """
    if isinstance(evidence, AttestedSectorEvidence):
        evidence, attestation = evidence.evidence, evidence.attestation
    now = utc(now) if now is not None else utc(datetime.now(ZoneInfo("UTC")))
    _hard_checks(evidence, now)
    try:
        if evidence.evidence_kind == SectorEvidenceKind.CURRENT_SNAPSHOT:
            observed = evidence.retrieved_at
            reasons = (R.CURRENT_CLASSIFICATION_NOT_HISTORICAL,)
            snapshot = HistoricalSectorSnapshot(evidence.symbol, evidence.exchange, evidence.source, evidence.scheme,
                f"{evidence.version}@{observed.isoformat()}", evidence.sector_id, observed,
                VerificationStatus.CURRENT_ONLY_UNVERIFIED, sector_name=evidence.sector_name,
                benchmark=evidence.benchmark, observed_at=observed, available_at=observed,
                provenance_json=_provenance(evidence, {"point_in_time_status": "CURRENT_ONLY_UNVERIFIED_HISTORY"}),
                warnings=reasons)
            return SectorDecision(snapshot, False, reasons, evidence)
        reasons = _soft_reasons(evidence) + _attestation_reasons(evidence, attestation)
        reasons = tuple(dict.fromkeys(reasons))
        blocking = tuple(r for r in reasons if r not in NON_BLOCKING)
        if not blocking:
            snapshot = HistoricalSectorSnapshot(evidence.symbol, evidence.exchange, evidence.source, evidence.scheme,
                evidence.version, evidence.sector_id, evidence.valid_from, VerificationStatus.VERIFIED_POINT_IN_TIME,
                sector_name=attestation.sector_name or evidence.sector_name, benchmark=attestation.benchmark,
                observed_at=attestation.available_at, available_at=attestation.available_at,
                valid_until=evidence.valid_until,
                provenance_json=_provenance(evidence, {"verification_basis": VERIFICATION_BASIS,
                    "verifier": attestation.verifier, "verifier_version": attestation.verifier_version,
                    "verified_source_type": attestation.source_type, "verifier_basis": attestation.basis,
                    "benchmark_verified": attestation.benchmark is not None,
                    "observed_at_semantics": "PUBLIC_OBSERVATION_AT_ATTESTED_PUBLICATION_NOT_RETRIEVAL_TIME"}),
                warnings=reasons)
        else:
            # Claimed dates and benchmark are evidence only; with no clocks the record is never replay-eligible.
            snapshot = HistoricalSectorSnapshot(evidence.symbol, evidence.exchange, evidence.source, evidence.scheme,
                evidence.version, evidence.sector_id, evidence.valid_from, VerificationStatus.UNVERIFIED,
                sector_name=evidence.sector_name, valid_until=evidence.valid_until,
                provenance_json=_provenance(evidence, {
                    "claimed_available_at": evidence.available_at.isoformat() if evidence.available_at else None,
                    "unverified_reasons": list(reasons)}),
                warnings=reasons)
    except RecordValidationError as error:
        raise SectorEvidenceError(R.MALFORMED_SOURCE, error.reason) from None
    return SectorDecision(snapshot, not blocking, reasons, evidence)


def current_classification_records(classifications, *, observed_at, exchange="NSE"):
    """Today's project/provider classifications as CURRENT_ONLY_UNVERIFIED records, effective only from observation.

    Each observation gets its own version so re-observing unchanged config never collides.
    """
    from dataclasses import replace
    observed_at = utc(observed_at)
    return [snapshot_from_current_classification(
                replace(c, version=f"{c.version}@{observed_at.isoformat()}"), exchange=exchange, observed_at=observed_at)
            for c in classifications if c.sector_id != "UNKNOWN"]


def _overlaps(a, b):
    end_a, end_b = a.valid_until, b.valid_until
    return (end_b is None or a.valid_from < end_b) and (end_a is None or b.valid_from < end_a)


def plan_revisions(decisions, existing):
    """Reject verified classifications whose relation to overlapping verified peers is not causally explained."""
    accepted, rejected = [], []
    known = [s for s in existing if s.is_verified and s.available_at is not None]
    for decision in decisions:
        snapshot, reason = decision.snapshot, None
        if snapshot.is_verified:
            peers = [s for s in known if s.symbol == snapshot.symbol and s.scheme == snapshot.scheme
                     and s.identity() != snapshot.identity()]
            target = decision.evidence.revision_of
            if target is not None:
                matches = [s for s in peers if s.source == snapshot.source and s.version == target]
                if not matches:
                    reason = R.REVISION_TARGET_MISSING
                elif any(snapshot.available_at <= s.available_at for s in matches):
                    reason = R.REVISION_ORDER_INVALID
            if reason is None and any(
                    _overlaps(snapshot, s) and classification_key(s) != classification_key(snapshot)
                    and not (revises(snapshot, s) or revises(s, snapshot) or succeeds(snapshot, s) or succeeds(s, snapshot))
                    for s in peers):
                reason = R.AMBIGUOUS_HISTORICAL_SECTOR
        if reason:
            rejected.append((reason, decision))
        else:
            accepted.append(decision)
            if snapshot.is_verified:
                known.append(snapshot)
    return accepted, rejected
