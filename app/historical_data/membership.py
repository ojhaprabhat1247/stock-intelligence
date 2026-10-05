"""Point-in-time universe-membership evidence.

Provider-independent membership evidence is converted into the existing
HistoricalUniverseSnapshot and stored only through UniverseArchive.ingest.

Clocks:
- membership_as_of: when the listed membership became effective.
- available_at: when the membership was publicly available, attested by the
  source (publication timestamp, or end of the publication day in IST when only
  a date is published). Never the download or ingestion time.
- archive observed_at: set to available_at, i.e. the earliest instant the market
  could observe it. Our own retrieval time (evidence.observed_at) is kept in
  the ingest receipt, so re-ingesting an identical document stays a DUPLICATE.

A record is VERIFIED_POINT_IN_TIME only when an official historical source
proves both the effective date and the publication availability, and the list
is complete for its claimed universe. Anything else is stored (when allowed)
as UNVERIFIED evidence without clocks, which replay can never select.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import Enum
import re
from typing import Protocol
from zoneinfo import ZoneInfo

from app.backtesting.models import utc
from .models import (SYMBOL_PATTERN, HistoricalUniverseSnapshot, RecordValidationError, SurvivorshipStatus,
                     VerificationStatus)
from .universe_archive import snapshot_from_current_universe

IST = ZoneInfo("Asia/Kolkata")
MEMBERSHIP_SOURCE_SCHEMA = "historical-membership-source-v1"
VERIFICATION_BASIS = "OFFICIAL_HISTORICAL_MEMBERSHIP_EFFECTIVE_AND_PUBLICATION_DATED"
UNIVERSE_ID_PATTERN = re.compile(r"[A-Z][A-Z0-9_]{2,63}")
CUSTOM_PREFIX = "CUSTOM_"


class MembershipReason:
    UNKNOWN_UNIVERSE_ID = "UNKNOWN_UNIVERSE_ID"
    UNIVERSE_IDENTITY_MISMATCH = "UNIVERSE_IDENTITY_MISMATCH"
    MISSING_EFFECTIVE_DATE = "MISSING_EFFECTIVE_DATE"
    INVALID_SOURCE_PROVENANCE = "INVALID_SOURCE_PROVENANCE"
    MALFORMED_SOURCE = "MALFORMED_MEMBERSHIP_SOURCE"
    AMBIGUOUS_DUPLICATE_SYMBOLS = "AMBIGUOUS_DUPLICATE_SYMBOLS"
    INCOMPLETE_CLAIMED_UNIVERSE = "INCOMPLETE_CLAIMED_UNIVERSE"
    PUBLICATION_AVAILABILITY_UNVERIFIED = "PUBLICATION_AVAILABILITY_UNVERIFIED"
    EFFECTIVE_DATE_UNVERIFIED = "EFFECTIVE_DATE_UNVERIFIED"
    SOURCE_NOT_OFFICIAL_HISTORICAL = "SOURCE_NOT_OFFICIAL_HISTORICAL"
    CURRENT_SNAPSHOT_BACKDATED = "CURRENT_SNAPSHOT_BACKDATED"
    CUSTOM_UNIVERSE_NOT_VERIFIABLE = "CUSTOM_UNIVERSE_NOT_VERIFIABLE"
    FUTURE_DATED = "FUTURE_DATED_MEMBERSHIP_EVIDENCE"
    PUBLISHED_AFTER_RETRIEVAL = "PUBLISHED_AFTER_RETRIEVAL"
    CONFLICTING_SOURCE_REVISION = "CONFLICTING_SOURCE_REVISION"
    REVISION_TARGET_MISSING = "REVISION_TARGET_MISSING"
    REVISION_ORDER_INVALID = "REVISION_ORDER_INVALID"


class MembershipError(ValueError):
    def __init__(self, reason, detail=""):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


class UniverseKind(str, Enum):
    INDEX_CONSTITUENTS = "INDEX_CONSTITUENTS"
    EXCHANGE_LISTED_EQUITY = "EXCHANGE_LISTED_EQUITY"
    CUSTOM_SCAN = "CUSTOM_SCAN"


class EvidenceKind(str, Enum):
    HISTORICAL_SOURCE = "HISTORICAL_SOURCE"
    CURRENT_SNAPSHOT = "CURRENT_SNAPSHOT"
    CUSTOM_DEFINITION = "CUSTOM_DEFINITION"


class SourceCategory(str, Enum):
    OFFICIAL_INDEX_CONSTITUENT_FILE = "OFFICIAL_INDEX_CONSTITUENT_FILE"
    OFFICIAL_EXCHANGE_SECURITIES_FILE = "OFFICIAL_EXCHANGE_SECURITIES_FILE"
    ARCHIVED_OFFICIAL_FILE_CAPTURE = "ARCHIVED_OFFICIAL_FILE_CAPTURE"
    USER_SUPPLIED_UNOFFICIAL = "USER_SUPPLIED_UNOFFICIAL"
    CURRENT_PROVIDER_SNAPSHOT = "CURRENT_PROVIDER_SNAPSHOT"
    CUSTOM_DEFINITION = "CUSTOM_DEFINITION"


class EffectiveBasis(str, Enum):
    OFFICIAL_EFFECTIVE_DATE = "OFFICIAL_EFFECTIVE_DATE"
    IN_EFFECT_AT_OBSERVATION = "IN_EFFECT_AT_OBSERVATION"
    UNKNOWN = "UNKNOWN"


class AvailabilityBasis(str, Enum):
    OFFICIAL_PUBLICATION_TIMESTAMP = "OFFICIAL_PUBLICATION_TIMESTAMP"
    OFFICIAL_PUBLICATION_DATE = "OFFICIAL_PUBLICATION_DATE"
    ARCHIVE_CAPTURE_TIMESTAMP = "ARCHIVE_CAPTURE_TIMESTAMP"
    RETRIEVAL_TIME_ONLY = "RETRIEVAL_TIME_ONLY"
    UNKNOWN = "UNKNOWN"


class Completeness(str, Enum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class UniverseDefinition:
    universe_id: str
    kind: UniverseKind
    exchange: str
    nominal_size: int | None
    description: str


REGISTRY = {d.universe_id: d for d in (
    UniverseDefinition("NSE_NIFTY_50", UniverseKind.INDEX_CONSTITUENTS, "NSE", 50, "NIFTY 50 index constituents"),
    UniverseDefinition("NSE_NIFTY_NEXT_50", UniverseKind.INDEX_CONSTITUENTS, "NSE", 50, "NIFTY NEXT 50 constituents"),
    UniverseDefinition("NSE_NIFTY_100", UniverseKind.INDEX_CONSTITUENTS, "NSE", 100, "NIFTY 100 index constituents"),
    UniverseDefinition("NSE_NIFTY_200", UniverseKind.INDEX_CONSTITUENTS, "NSE", 200, "NIFTY 200 index constituents"),
    UniverseDefinition("NSE_NIFTY_500", UniverseKind.INDEX_CONSTITUENTS, "NSE", 500, "NIFTY 500 index constituents"),
    UniverseDefinition("NSE_LISTED_EQUITY", UniverseKind.EXCHANGE_LISTED_EQUITY, "NSE", None,
                       "All NSE-listed equity securities (exchange-wide, not an index)"),
)}

OFFICIAL_CATEGORY_FOR_KIND = {
    UniverseKind.INDEX_CONSTITUENTS: SourceCategory.OFFICIAL_INDEX_CONSTITUENT_FILE,
    UniverseKind.EXCHANGE_LISTED_EQUITY: SourceCategory.OFFICIAL_EXCHANGE_SECURITIES_FILE,
}
OFFICIAL_PUBLICATION_BASES = {AvailabilityBasis.OFFICIAL_PUBLICATION_TIMESTAMP, AvailabilityBasis.OFFICIAL_PUBLICATION_DATE}


def universe_definition(universe_id, exchange="NSE"):
    """Stable identity. Index, exchange-wide and custom universes never share an id."""
    value = universe_id.strip().upper() if isinstance(universe_id, str) else ""
    if value in REGISTRY:
        return REGISTRY[value]
    if value.startswith(CUSTOM_PREFIX) and UNIVERSE_ID_PATTERN.fullmatch(value) and len(value) > len(CUSTOM_PREFIX):
        return UniverseDefinition(value, UniverseKind.CUSTOM_SCAN, exchange.strip().upper(), None, "Custom scan universe")
    raise MembershipError(MembershipReason.UNKNOWN_UNIVERSE_ID, value or repr(universe_id))


def normalize_symbols(values):
    """Deterministic: strip, upper-case, sort. Duplicates are ambiguous; renames are never guessed."""
    if isinstance(values, str):
        raise MembershipError(MembershipReason.MALFORMED_SOURCE, "symbols must be a sequence")
    cleaned = []
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise MembershipError(MembershipReason.MALFORMED_SOURCE, "empty symbol")
        symbol = value.strip().upper()
        if not SYMBOL_PATTERN.fullmatch(symbol) or symbol.startswith("^"):
            raise MembershipError(MembershipReason.MALFORMED_SOURCE, f"invalid symbol {symbol!r}")
        cleaned.append(symbol)
    if len(set(cleaned)) != len(cleaned):
        raise MembershipError(MembershipReason.AMBIGUOUS_DUPLICATE_SYMBOLS,
                              ",".join(sorted({s for s in cleaned if cleaned.count(s) > 1})))
    return tuple(sorted(cleaned))


def effective_start(value):
    """A bare effective date means membership from the start of that IST day."""
    if value is None:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return datetime.combine(value, time(0), IST).astimezone(ZoneInfo("UTC"))
    return utc(value)


def publication_available_at(value, basis):
    """Date-only publication is only proven by the end of that IST day."""
    if value is None:
        return None
    if basis == AvailabilityBasis.OFFICIAL_PUBLICATION_DATE:
        day = value if isinstance(value, date) and not isinstance(value, datetime) else utc(value).astimezone(IST).date()
        return (datetime.combine(day, time(0), IST) + timedelta(days=1, microseconds=-1)).astimezone(ZoneInfo("UTC"))
    if isinstance(value, date) and not isinstance(value, datetime):
        raise MembershipError(MembershipReason.PUBLICATION_AVAILABILITY_UNVERIFIED, "timestamp basis requires a time")
    return utc(value)


@dataclass(frozen=True)
class MembershipEvidence:
    """What a HistoricalMembershipProvider returns. Claims, not yet a verdict."""
    universe_id: str
    exchange: str
    source: str
    source_category: SourceCategory
    evidence_kind: EvidenceKind
    version: str
    symbols: tuple
    membership_as_of: datetime | None
    effective_basis: EffectiveBasis
    available_at: datetime | None
    availability_basis: AvailabilityBasis
    observed_at: datetime
    completeness: Completeness = Completeness.UNKNOWN
    declared_count: int | None = None
    source_reference: str | None = None
    source_document_id: str | None = None
    source_document_sha256: str | None = None
    delisted_symbols: tuple = ()
    valid_until: datetime | None = None
    revision_of: str | None = None
    nominal_size_exception: str | None = None
    provenance: dict = field(default_factory=dict)

    def __post_init__(self):
        put = lambda name, value: object.__setattr__(self, name, value)
        try:
            for name, cls in (("source_category", SourceCategory), ("evidence_kind", EvidenceKind),
                              ("effective_basis", EffectiveBasis), ("availability_basis", AvailabilityBasis),
                              ("completeness", Completeness)):
                put(name, cls(getattr(self, name)))
        except ValueError as error:
            raise MembershipError(MembershipReason.MALFORMED_SOURCE, str(error)) from None
        for name in ("universe_id", "exchange", "source", "version"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise MembershipError(MembershipReason.INVALID_SOURCE_PROVENANCE, name)
            put(name, value.strip().upper() if name in ("universe_id", "exchange") else value.strip())
        put("symbols", normalize_symbols(self.symbols))
        put("delisted_symbols", normalize_symbols(self.delisted_symbols) if self.delisted_symbols else ())
        if not self.symbols:
            raise MembershipError(MembershipReason.MALFORMED_SOURCE, "no symbols")
        if set(self.delisted_symbols) - set(self.symbols):
            raise MembershipError(MembershipReason.MALFORMED_SOURCE, "delisted symbols must be listed members")
        if self.observed_at is None:
            raise MembershipError(MembershipReason.INVALID_SOURCE_PROVENANCE, "observed_at (retrieval time)")
        try:
            for name in ("observed_at", "valid_until"):
                value = getattr(self, name)
                put(name, None if value is None else utc(value))
            put("membership_as_of", effective_start(self.membership_as_of))
            put("available_at", publication_available_at(self.available_at, self.availability_basis))
        except (TypeError, ValueError, AttributeError) as error:
            if isinstance(error, MembershipError):
                raise
            raise MembershipError(MembershipReason.MALFORMED_SOURCE, "timestamp") from None
        if self.declared_count is not None and (isinstance(self.declared_count, bool)
                                                or not isinstance(self.declared_count, int) or self.declared_count < 1):
            raise MembershipError(MembershipReason.MALFORMED_SOURCE, "declared_count")
        if not isinstance(self.provenance, dict):
            raise MembershipError(MembershipReason.MALFORMED_SOURCE, "provenance")


@dataclass(frozen=True)
class MembershipDecision:
    snapshot: HistoricalUniverseSnapshot | None
    verified: bool
    reasons: tuple
    evidence: MembershipEvidence


class HistoricalMembershipProvider(Protocol):
    """Provider-independent contract: return dated membership evidence, never a verdict."""
    name: str

    def fetch(self, universe_id: str) -> tuple: ...


def _hard_checks(evidence, definition, now):
    if definition.kind == UniverseKind.CUSTOM_SCAN:
        if evidence.evidence_kind == EvidenceKind.HISTORICAL_SOURCE or evidence.source_category in OFFICIAL_CATEGORY_FOR_KIND.values():
            raise MembershipError(MembershipReason.UNIVERSE_IDENTITY_MISMATCH, "custom universe cannot carry index/exchange evidence")
    else:
        if evidence.evidence_kind == EvidenceKind.CUSTOM_DEFINITION or evidence.source_category == SourceCategory.CUSTOM_DEFINITION:
            raise MembershipError(MembershipReason.UNIVERSE_IDENTITY_MISMATCH, "custom definition cannot masquerade as " + definition.universe_id)
        official = OFFICIAL_CATEGORY_FOR_KIND[definition.kind]
        if evidence.source_category in OFFICIAL_CATEGORY_FOR_KIND.values() and evidence.source_category != official:
            raise MembershipError(MembershipReason.UNIVERSE_IDENTITY_MISMATCH, evidence.source_category.value)
        if evidence.exchange != definition.exchange:
            raise MembershipError(MembershipReason.UNIVERSE_IDENTITY_MISMATCH, "exchange")
    if evidence.evidence_kind == EvidenceKind.CURRENT_SNAPSHOT:
        if evidence.membership_as_of is not None and evidence.membership_as_of < evidence.observed_at:
            raise MembershipError(MembershipReason.CURRENT_SNAPSHOT_BACKDATED)
        if evidence.available_at is not None and evidence.available_at < evidence.observed_at:
            raise MembershipError(MembershipReason.CURRENT_SNAPSHOT_BACKDATED)
    elif evidence.membership_as_of is None:
        raise MembershipError(MembershipReason.MISSING_EFFECTIVE_DATE)
    if evidence.evidence_kind == EvidenceKind.HISTORICAL_SOURCE and not (
            evidence.source_reference and evidence.source_document_sha256
            and re.fullmatch(r"[0-9a-f]{64}", evidence.source_document_sha256)):
        raise MembershipError(MembershipReason.INVALID_SOURCE_PROVENANCE, "source_reference/source_document_sha256")
    if any(t is not None and t > now for t in (evidence.observed_at, evidence.available_at)):
        raise MembershipError(MembershipReason.FUTURE_DATED)
    if evidence.completeness == Completeness.COMPLETE:
        count = len(evidence.symbols)
        if evidence.declared_count is None or evidence.declared_count != count:
            raise MembershipError(MembershipReason.INCOMPLETE_CLAIMED_UNIVERSE,
                                  f"declared {evidence.declared_count}, listed {count}")
        if definition.nominal_size is not None and count != definition.nominal_size and not evidence.nominal_size_exception:
            raise MembershipError(MembershipReason.INCOMPLETE_CLAIMED_UNIVERSE,
                                  f"{definition.universe_id} expects {definition.nominal_size}, listed {count}")
    if evidence.valid_until is not None and evidence.membership_as_of is not None and evidence.valid_until <= evidence.membership_as_of:
        raise MembershipError(MembershipReason.MALFORMED_SOURCE, "valid_until")


def _soft_reasons(evidence, definition):
    """Reasons the evidence cannot be VERIFIED_POINT_IN_TIME; empty means verified."""
    reasons = []
    if evidence.evidence_kind == EvidenceKind.CURRENT_SNAPSHOT:
        return ["CURRENT_MEMBERSHIP_NOT_HISTORICAL"]
    if definition.kind == UniverseKind.CUSTOM_SCAN:
        return [MembershipReason.CUSTOM_UNIVERSE_NOT_VERIFIABLE]
    if evidence.source_category != OFFICIAL_CATEGORY_FOR_KIND[definition.kind]:
        reasons.append(MembershipReason.SOURCE_NOT_OFFICIAL_HISTORICAL)
    if evidence.effective_basis != EffectiveBasis.OFFICIAL_EFFECTIVE_DATE:
        reasons.append(MembershipReason.EFFECTIVE_DATE_UNVERIFIED)
    if evidence.availability_basis not in OFFICIAL_PUBLICATION_BASES or evidence.available_at is None:
        reasons.append(MembershipReason.PUBLICATION_AVAILABILITY_UNVERIFIED)
    elif evidence.available_at > evidence.observed_at:
        reasons.append(MembershipReason.PUBLISHED_AFTER_RETRIEVAL)
    if evidence.completeness != Completeness.COMPLETE:
        reasons.append(MembershipReason.INCOMPLETE_CLAIMED_UNIVERSE)
    return reasons


def _provenance(evidence, definition, extra):
    value = {"universe_kind": definition.kind.value, "evidence_kind": evidence.evidence_kind.value,
             "source_category": evidence.source_category.value, "source_reference": evidence.source_reference,
             "source_document_id": evidence.source_document_id,
             "source_document_sha256": evidence.source_document_sha256,
             "effective_basis": evidence.effective_basis.value,
             "availability_basis": evidence.availability_basis.value,
             "completeness": evidence.completeness.value, "declared_count": evidence.declared_count,
             "revision_of": evidence.revision_of, "nominal_size_exception": evidence.nominal_size_exception,
             "source_provenance": evidence.provenance}
    value.update(extra)
    return value


def decide(evidence, *, now=None):
    """Convert evidence into a HistoricalUniverseSnapshot. Hard failures raise MembershipError."""
    now = utc(now) if now is not None else utc(datetime.now(ZoneInfo("UTC")))
    definition = universe_definition(evidence.universe_id, evidence.exchange)
    _hard_checks(evidence, definition, now)
    reasons = tuple(_soft_reasons(evidence, definition))
    try:
        if evidence.evidence_kind == EvidenceKind.CURRENT_SNAPSHOT:
            observed = evidence.observed_at
            snapshot = HistoricalUniverseSnapshot(definition.universe_id, evidence.exchange, evidence.source,
                evidence.version, evidence.symbols, observed, SurvivorshipStatus.NOT_SURVIVORSHIP_FREE, False,
                VerificationStatus.CURRENT_ONLY_UNVERIFIED, observed_at=observed, available_at=observed,
                provenance_json=_provenance(evidence, definition, {"point_in_time_status": "CURRENT_ONLY_NOT_SURVIVORSHIP_FREE"}),
                warnings=("CURRENT_MEMBERSHIP_NOT_HISTORICAL",))
        elif not reasons:
            snapshot = HistoricalUniverseSnapshot(definition.universe_id, evidence.exchange, evidence.source,
                evidence.version, evidence.symbols, evidence.membership_as_of,
                SurvivorshipStatus.SURVIVORSHIP_FREE_VERIFIED, True, VerificationStatus.VERIFIED_POINT_IN_TIME,
                observed_at=evidence.available_at, available_at=evidence.available_at,
                valid_until=evidence.valid_until, delisted_symbols=evidence.delisted_symbols,
                provenance_json=_provenance(evidence, definition, {"verification_basis": VERIFICATION_BASIS,
                    "observed_at_semantics": "PUBLIC_OBSERVATION_AT_ATTESTED_PUBLICATION"}))
        else:
            # Claimed dates are evidence only; with no clocks the record is never replay-eligible.
            snapshot = HistoricalUniverseSnapshot(definition.universe_id, evidence.exchange, evidence.source,
                evidence.version, evidence.symbols, evidence.membership_as_of,
                SurvivorshipStatus.NOT_SURVIVORSHIP_FREE, False, VerificationStatus.UNVERIFIED,
                valid_until=evidence.valid_until,
                provenance_json=_provenance(evidence, definition, {
                    "claimed_available_at": evidence.available_at.isoformat() if evidence.available_at else None,
                    "claimed_delisted_symbols": list(evidence.delisted_symbols),
                    "unverified_reasons": list(reasons)}),
                warnings=reasons)
    except RecordValidationError as error:
        raise MembershipError(MembershipReason.MALFORMED_SOURCE, error.reason) from None
    return MembershipDecision(snapshot, not reasons, reasons, evidence)


def current_snapshot_evidence(universe_id, snapshot):
    """Today's universe (e.g. the Angel instrument master) as CURRENT_SNAPSHOT evidence only."""
    record = snapshot_from_current_universe(universe_id, snapshot)
    return MembershipEvidence(record.universe_id, record.exchange, record.source,
        SourceCategory.CURRENT_PROVIDER_SNAPSHOT, EvidenceKind.CURRENT_SNAPSHOT, record.version, record.symbols,
        None, EffectiveBasis.IN_EFFECT_AT_OBSERVATION, None, AvailabilityBasis.RETRIEVAL_TIME_ONLY,
        record.observed_at, provenance={"point_in_time_status": snapshot.point_in_time_status})


class CurrentUniverseMembershipProvider:
    """Wraps the live UniverseService/instrument master. Output is always CURRENT_SNAPSHOT."""
    name = "CURRENT_UNIVERSE"

    def __init__(self, load_snapshot):
        self.load_snapshot = load_snapshot

    def fetch(self, universe_id):
        snapshot = self.load_snapshot()
        if not snapshot.instruments:
            return ()
        return (current_snapshot_evidence(universe_id, snapshot),)


def plan_revisions(decisions, existing):
    """Reject same-effective-date verified snapshots whose ordering is not an explicit, causal revision."""
    accepted, rejected = [], []
    known = [s for s in existing if s.is_verified]
    for decision in decisions:
        snapshot = decision.snapshot
        reason = None
        if snapshot.is_verified:
            peers = [s for s in known if s.universe_id == snapshot.universe_id
                     and s.membership_as_of == snapshot.membership_as_of
                     and (s.source, s.version) != (snapshot.source, snapshot.version)]
            target = decision.evidence.revision_of
            if target is not None:
                matches = [s for s in peers if s.version == target]
                if not matches:
                    reason = MembershipReason.REVISION_TARGET_MISSING
                elif any(snapshot.available_at <= s.available_at for s in matches):
                    reason = MembershipReason.REVISION_ORDER_INVALID
                elif any(s.symbols != snapshot.symbols and s.version != target
                         and s.available_at >= snapshot.available_at for s in peers):
                    reason = MembershipReason.CONFLICTING_SOURCE_REVISION
            elif any(s.symbols != snapshot.symbols for s in peers):
                reason = MembershipReason.CONFLICTING_SOURCE_REVISION
        if reason:
            rejected.append((reason, decision))
        else:
            accepted.append(decision)
            if snapshot.is_verified:
                known.append(snapshot)
    return accepted, rejected
