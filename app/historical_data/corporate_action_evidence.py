"""Corporate-action evidence, trusted attestation and share-count reconciliation.

Four separate truths are never collapsed into one clock or one boolean:

1. Announcement: when the market could know (announced_at -> available_at).
2. Ex/effective date: when share economics changed (ex_date).
3. Terms: ratio_from -> ratio_to shares, cash amount, rights terms.
4. Reconciliation: whether the terms agree with independent verified evidence.

Trust boundary (same as historical membership): CSV/JSON fields, CLI flags,
source categories, URLs, dates, ratios and a document sha256 are evidence
CLAIMS. A record becomes VERIFIED_POINT_IN_TIME only through an attestation
issued by attest() using a code-registered TrustedCorporateActionVerifier that
derives every fact from the source document. TRUSTED_VERIFIERS is empty in
production: no defensible source-specific verifier exists yet.

Clocks:
- retrieved_at: our fetch time. Receipt only; never availability.
- announced_at: attested official publication time (date-only -> start of IST day).
- available_at: attested publication timestamp, or end of the IST publication
  day when only a date is proven. Never the ex date, never ingestion time.
- observed_at (stored record): attested public observation, equal to
  available_at because the archive core requires observed_at <= available_at.
- ingested_at: archive clock, set by ingestion only.

Reconciliation (VERIFIED_RECONCILIATION) is a separate immutable revision. In
V1 it is only produced for SPLIT/BONUS records whose announcement and terms are
verified, by comparing the ex-date open with the previous session close from
VERIFIED_POINT_IN_TIME archived bars. It becomes available only when those bars
are. DIVIDEND/RIGHTS/MERGER/DEMERGER are never reconciled into price factors.
"""
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from enum import Enum
from hashlib import sha256
from math import isfinite, log
import re
from typing import Protocol
from zoneinfo import ZoneInfo

from app.backtesting.models import utc
from .corporate_actions import SHARE_COUNT_ACTIONS, action_key, details, erases_effective_history
from .market_archive import MarketArchive
from .membership import AvailabilityBasis, publication_available_at
from .models import (CORPORATE_ACTION_TYPES, SYMBOL_PATTERN, CorporateActionEvent, RecordValidationError,
                     VerificationStatus)

IST = ZoneInfo("Asia/Kolkata")
CORPORATE_ACTION_SOURCE_SCHEMA = "corporate-action-source-v1"
VERIFICATION_BASIS = "TRUSTED_SOURCE_VERIFIER_ATTESTED_ANNOUNCEMENT"
PRICE_BASIS_RECONCILIATION = "VERIFIED_BAR_PRICE_BASIS"
PRICE_BASIS_TOLERANCE = 0.15
MAX_PRE_EX_GAP_DAYS = 7
REF_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}")


class CorporateActionReason:
    MALFORMED_SOURCE = "MALFORMED_SOURCE"
    INVALID_SOURCE_PROVENANCE = "INVALID_SOURCE_PROVENANCE"
    INVALID_ACTION = "INVALID_ACTION_TERMS"
    EX_DATE_REQUIRED = "EX_DATE_REQUIRED"
    FUTURE_RETRIEVAL = "FUTURE_RETRIEVAL_TIME"
    TRUSTED_VERIFIER_ATTESTATION_REQUIRED = "TRUSTED_VERIFIER_ATTESTATION_REQUIRED"
    UNTRUSTED_VERIFIER = "UNTRUSTED_VERIFIER"
    UNTRUSTED_ATTESTATION = "UNTRUSTED_ATTESTATION"
    ATTESTATION_MISMATCH = "ATTESTATION_MISMATCH"
    PUBLICATION_AVAILABILITY_UNVERIFIED = "PUBLICATION_AVAILABILITY_UNVERIFIED"
    PUBLISHED_AFTER_RETRIEVAL = "PUBLISHED_AFTER_RETRIEVAL"
    EX_DATE_UNVERIFIED = "EX_DATE_UNVERIFIED"
    TERMS_UNVERIFIED = "TERMS_UNVERIFIED"
    CURRENT_SNAPSHOT_NOT_HISTORICAL = "CURRENT_SNAPSHOT_NOT_HISTORICAL"
    REVISION_TARGET_MISSING = "REVISION_TARGET_MISSING"
    REVISION_ORDER_INVALID = "REVISION_ORDER_INVALID"
    UNEXPLAINED_REVISION = "UNEXPLAINED_SAME_ACTION_REVISION"
    EFFECTIVE_HISTORY_REVISION = "REVISION_AFTER_EFFECTIVE_DATE_WITHOUT_TRUSTED_PROOF"
    RECONCILIATION_NOT_APPLICABLE = "RECONCILIATION_NOT_APPLICABLE"
    RECONCILIATION_PREREQUISITE = "RECONCILIATION_REQUIRES_VERIFIED_TERMS"
    RECONCILIATION_BARS_UNAVAILABLE = "RECONCILIATION_VERIFIED_BARS_UNAVAILABLE"
    RECONCILIATION_INCONCLUSIVE = "RECONCILIATION_PRICE_BASIS_INCONCLUSIVE"
    RECONCILIATION_CONTRADICTED = "RECONCILIATION_PRICE_BASIS_CONTRADICTS_TERMS"


R = CorporateActionReason
FATAL = {R.TRUSTED_VERIFIER_ATTESTATION_REQUIRED, R.UNTRUSTED_ATTESTATION, R.ATTESTATION_MISMATCH,
         R.PUBLICATION_AVAILABILITY_UNVERIFIED, R.PUBLISHED_AFTER_RETRIEVAL}


class CorporateActionError(ValueError):
    def __init__(self, reason, detail=""):
        super().__init__(reason if not detail else f"{reason}: {detail}")
        self.reason, self.detail = reason, detail


class ActionSourceCategory(str, Enum):
    OFFICIAL_EXCHANGE_FILING = "OFFICIAL_EXCHANGE_FILING"
    OFFICIAL_EXCHANGE_CORPORATE_ACTION_FEED = "OFFICIAL_EXCHANGE_CORPORATE_ACTION_FEED"
    USER_SUPPLIED_UNOFFICIAL = "USER_SUPPLIED_UNOFFICIAL"
    CURRENT_PROVIDER_SNAPSHOT = "CURRENT_PROVIDER_SNAPSHOT"


class ActionEvidenceKind(str, Enum):
    HISTORICAL_SOURCE = "HISTORICAL_SOURCE"
    CURRENT_SNAPSHOT = "CURRENT_SNAPSHOT"


class Lifecycle(str, Enum):
    ACTIVE = "ACTIVE"
    CANCELLED = "CANCELLED"


class EvidenceState(str, Enum):
    UNVERIFIED = "UNVERIFIED"
    CURRENT_ONLY_UNVERIFIED = "CURRENT_ONLY_UNVERIFIED"
    VERIFIED_ANNOUNCEMENT = "VERIFIED_ANNOUNCEMENT"
    VERIFIED_TERMS = "VERIFIED_TERMS"
    VERIFIED_RECONCILIATION = "VERIFIED_RECONCILIATION"
    CANCELLED = "CANCELLED"


ADJUSTMENT_SUPPORT = {"SPLIT": "SHARE_COUNT_FACTOR", "BONUS": "SHARE_COUNT_FACTOR",
                      "DIVIDEND": "NOT_A_PRICE_FACTOR_TOTAL_RETURN_FUTURE_WORK",
                      "RIGHTS": "UNSUPPORTED_V1_NO_THEORETICAL_EX_RIGHTS",
                      "MERGER": "UNSUPPORTED_V1", "DEMERGER": "UNSUPPORTED_V1"}


def bonus_ratio(new_shares, held_shares):
    """BONUS a:b (a new for every b held) as (ratio_from, ratio_to) old->new shares."""
    return float(held_shares), float(held_shares + new_shares)


def _day(value, name):
    if value is None:
        return None
    if isinstance(value, datetime):
        raise CorporateActionError(R.MALFORMED_SOURCE, f"{name} must be a date")
    if isinstance(value, date):
        return value.isoformat()
    try:
        return date.fromisoformat(str(value).strip()).isoformat()
    except ValueError:
        raise CorporateActionError(R.MALFORMED_SOURCE, name) from None


def _number(value, name):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise CorporateActionError(R.MALFORMED_SOURCE, name)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise CorporateActionError(R.MALFORMED_SOURCE, name) from None
    if not isfinite(number):
        raise CorporateActionError(R.MALFORMED_SOURCE, name)
    return number


def _aware(value, name):
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        try:
            value = (date.fromisoformat(text) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text)
                     else datetime.fromisoformat(text.replace("Z", "+00:00")))
        except ValueError:
            raise CorporateActionError(R.MALFORMED_SOURCE, name) from None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise CorporateActionError(R.MALFORMED_SOURCE, f"{name} must be timezone-aware")
    return utc(value)


def announcement_clocks(value, basis):
    """(announced_at, available_at). Date-only proof is available at the end of that IST day."""
    if value is None:
        return None, None
    basis = AvailabilityBasis(basis)
    if basis == AvailabilityBasis.OFFICIAL_PUBLICATION_DATE:
        day = value if isinstance(value, date) and not isinstance(value, datetime) else utc(value).astimezone(IST).date()
        announced = datetime.combine(day, time(0), IST).astimezone(ZoneInfo("UTC"))
        return announced, publication_available_at(day, basis)
    if basis != AvailabilityBasis.OFFICIAL_PUBLICATION_TIMESTAMP:
        return None, None
    if isinstance(value, date) and not isinstance(value, datetime):
        raise CorporateActionError(R.PUBLICATION_AVAILABILITY_UNVERIFIED, "timestamp basis requires a time")
    return utc(value), utc(value)


@dataclass(frozen=True)
class CorporateActionEvidence:
    """Claims about one corporate action from one source document. Never a verdict."""
    symbol: str
    exchange: str
    source: str
    source_category: ActionSourceCategory
    evidence_kind: ActionEvidenceKind
    action_ref: str
    version: str
    action_type: str
    ex_date: str | None
    retrieved_at: datetime
    announced: date | datetime | None = None
    announcement_basis: AvailabilityBasis = AvailabilityBasis.UNKNOWN
    record_date: str | None = None
    payment_date: str | None = None
    ratio_from: float | None = None
    ratio_to: float | None = None
    cash_amount: float | None = None
    currency: str | None = None
    rights_price: float | None = None
    lifecycle: Lifecycle = Lifecycle.ACTIVE
    revision_of: str | None = None
    prior_effect_disproved: bool = False
    source_reference: str | None = None
    source_document_id: str | None = None
    source_document_sha256: str | None = None
    provenance: dict = field(default_factory=dict)

    def __post_init__(self):
        put = lambda name, value: object.__setattr__(self, name, value)
        try:
            put("source_category", ActionSourceCategory(self.source_category))
            put("evidence_kind", ActionEvidenceKind(self.evidence_kind))
            put("announcement_basis", AvailabilityBasis(self.announcement_basis))
            put("lifecycle", self.lifecycle if isinstance(self.lifecycle, Lifecycle)
                else Lifecycle(str(self.lifecycle).strip().upper()))
        except ValueError as error:
            raise CorporateActionError(R.MALFORMED_SOURCE, str(error)) from None
        symbol = self.symbol.strip().upper() if isinstance(self.symbol, str) else ""
        if not SYMBOL_PATTERN.fullmatch(symbol):
            raise CorporateActionError(R.MALFORMED_SOURCE, "symbol")
        put("symbol", symbol)
        for name in ("exchange", "source", "action_ref", "version", "action_type"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise CorporateActionError(R.INVALID_SOURCE_PROVENANCE, name)
            put(name, value.strip().upper() if name in ("exchange", "action_type") else value.strip())
        for name in ("action_ref", "version"):
            if not REF_PATTERN.fullmatch(getattr(self, name)):
                raise CorporateActionError(R.MALFORMED_SOURCE, name)
        if self.revision_of is not None and not REF_PATTERN.fullmatch(str(self.revision_of)):
            raise CorporateActionError(R.MALFORMED_SOURCE, "revision_of")
        if not isinstance(self.prior_effect_disproved, bool):
            raise CorporateActionError(R.MALFORMED_SOURCE, "prior_effect_disproved")
        for name in ("ex_date", "record_date", "payment_date"):
            put(name, _day(getattr(self, name), name))
        for name in ("ratio_from", "ratio_to", "cash_amount", "rights_price"):
            put(name, _number(getattr(self, name), name))
        put("announced", _aware(self.announced, "announced"))
        if self.retrieved_at is None:
            raise CorporateActionError(R.INVALID_SOURCE_PROVENANCE, "retrieved_at")
        put("retrieved_at", _aware(self.retrieved_at, "retrieved_at"))
        if not isinstance(self.retrieved_at, datetime):
            raise CorporateActionError(R.MALFORMED_SOURCE, "retrieved_at must be a timestamp")
        if self.currency is not None:
            put("currency", str(self.currency).strip().upper() or None)
        if not isinstance(self.provenance, dict):
            raise CorporateActionError(R.MALFORMED_SOURCE, "provenance")

    @property
    def action_key(self):
        return f"{self.source}:{self.exchange}:{self.symbol}:{self.action_ref}"

    @property
    def action_id(self):
        return f"{self.action_key}@{self.version}"


@dataclass(frozen=True)
class TrustedCorporateActionAttestation:
    """Facts a registered verifier derived from the source document (None = not proven)."""
    verifier: str
    verifier_version: str
    source_type: str
    source_document_sha256: str
    symbol: str
    exchange: str
    source: str
    action_ref: str
    version: str
    action_type: str
    lifecycle: str
    announced_at: datetime | None
    available_at: datetime | None
    ex_date: str | None
    record_date: str | None
    ratio_from: float | None
    ratio_to: float | None
    cash_amount: float | None
    currency: str | None
    rights_price: float | None
    terms_verified: bool
    basis: str
    prior_effect_disproved: bool = False


@dataclass(frozen=True)
class AttestedCorporateAction:
    evidence: CorporateActionEvidence
    attestation: TrustedCorporateActionAttestation


class TrustedCorporateActionVerifier(Protocol):
    """Source-specific verifier (e.g. an NSE filing parser with authenticated broadcast times).

    attest() must derive every fact from ``document`` and the verifier's own
    authoritative lookups, never from the evidence claims.
    """
    name: str
    version: str

    def attest(self, evidence: CorporateActionEvidence, document: bytes) -> dict | None: ...


# Code-registered only. Intentionally empty: no defensible source-specific verifier exists yet.
TRUSTED_VERIFIERS = {}
_ISSUED_ATTESTATIONS = set()


def register_trusted_verifier(verifier):
    TRUSTED_VERIFIERS[verifier.name] = verifier


def unregister_trusted_verifier(name):
    TRUSTED_VERIFIERS.pop(name, None)


def attest(verifier_name, evidence, document):
    """Run a registered verifier on the document bytes. Returns AttestedCorporateAction or the bare evidence."""
    verifier = TRUSTED_VERIFIERS.get(verifier_name)
    if verifier is None:
        raise CorporateActionError(R.UNTRUSTED_VERIFIER, str(verifier_name))
    if not isinstance(document, (bytes, bytearray)):
        raise CorporateActionError(R.INVALID_SOURCE_PROVENANCE, "document bytes required")
    facts = verifier.attest(evidence, bytes(document))
    if not facts:
        return evidence
    try:
        basis = facts.get("announcement_basis") or AvailabilityBasis.UNKNOWN
        announced, available = announcement_clocks(_aware(facts.get("announced"), "announced"), basis)
        attestation = TrustedCorporateActionAttestation(
            verifier.name, str(verifier.version), str(facts["source_type"]), sha256(bytes(document)).hexdigest(),
            str(facts["symbol"]).strip().upper(), str(facts["exchange"]).strip().upper(), str(facts["source"]),
            str(facts["action_ref"]), str(facts["version"]), str(facts["action_type"]).strip().upper(),
            str(facts.get("lifecycle") or Lifecycle.ACTIVE.value).upper(), announced, available,
            _day(facts.get("ex_date"), "ex_date"), _day(facts.get("record_date"), "record_date"),
            _number(facts.get("ratio_from"), "ratio_from"), _number(facts.get("ratio_to"), "ratio_to"),
            _number(facts.get("cash_amount"), "cash_amount"),
            str(facts["currency"]).upper() if facts.get("currency") else None,
            _number(facts.get("rights_price"), "rights_price"), facts.get("terms_verified") is True, str(facts["basis"]),
            facts.get("prior_effect_disproved") is True)
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        if isinstance(error, CorporateActionError):
            raise
        raise CorporateActionError(R.ATTESTATION_MISMATCH, "verifier returned malformed facts") from None
    _ISSUED_ATTESTATIONS.add(attestation)
    return AttestedCorporateAction(evidence, attestation)


@dataclass(frozen=True)
class CorporateActionDecision:
    record: CorporateActionEvent
    state: EvidenceState
    reasons: tuple
    evidence: CorporateActionEvidence

    @property
    def verified(self):
        return self.record.is_verified


def _hard_checks(evidence, now):
    if evidence.action_type not in CORPORATE_ACTION_TYPES:
        raise CorporateActionError(R.INVALID_ACTION, "action_type")
    if evidence.ex_date is None:
        # CorporateActionEvent requires an ex date; record the action once an ex/record date notice exists.
        raise CorporateActionError(R.EX_DATE_REQUIRED)
    if evidence.retrieved_at > now:
        raise CorporateActionError(R.FUTURE_RETRIEVAL)
    if evidence.evidence_kind == ActionEvidenceKind.HISTORICAL_SOURCE and not (
            evidence.source_document_sha256 and re.fullmatch(r"[0-9a-f]{64}", evidence.source_document_sha256)):
        raise CorporateActionError(R.INVALID_SOURCE_PROVENANCE, "source_document_sha256")
    if evidence.evidence_kind == ActionEvidenceKind.CURRENT_SNAPSHOT and (
            evidence.source_category != ActionSourceCategory.CURRENT_PROVIDER_SNAPSHOT):
        raise CorporateActionError(R.CURRENT_SNAPSHOT_NOT_HISTORICAL, "current evidence must be CURRENT_PROVIDER_SNAPSHOT")
    if evidence.source_category == ActionSourceCategory.CURRENT_PROVIDER_SNAPSHOT and (
            evidence.evidence_kind != ActionEvidenceKind.CURRENT_SNAPSHOT):
        raise CorporateActionError(R.CURRENT_SNAPSHOT_NOT_HISTORICAL, "current provider data cannot be historical evidence")
    if evidence.lifecycle == Lifecycle.CANCELLED and not evidence.revision_of:
        raise CorporateActionError(R.REVISION_TARGET_MISSING, "cancellation must name the version it cancels")
    kind = evidence.action_type
    if kind in SHARE_COUNT_ACTIONS and not (evidence.ratio_from and evidence.ratio_to
                                            and evidence.ratio_from > 0 and evidence.ratio_to > 0):
        raise CorporateActionError(R.INVALID_ACTION, "SPLIT/BONUS need positive ratio_from and ratio_to")
    if kind == "BONUS" and evidence.ratio_to <= evidence.ratio_from:
        raise CorporateActionError(R.INVALID_ACTION, "BONUS must increase share count")
    if kind == "DIVIDEND" and not (evidence.cash_amount and evidence.cash_amount > 0 and evidence.currency):
        raise CorporateActionError(R.INVALID_ACTION, "DIVIDEND needs a positive cash_amount and currency")
    if kind == "RIGHTS" and not (evidence.ratio_from and evidence.ratio_to and evidence.ratio_from > 0
                                 and evidence.ratio_to > 0):
        raise CorporateActionError(R.INVALID_ACTION, "RIGHTS need explicit ratio terms")
    if any(v is not None and v < 0 for v in (evidence.cash_amount, evidence.rights_price)):
        raise CorporateActionError(R.INVALID_ACTION, "negative amount")


def _attestation_reasons(evidence, attestation):
    if attestation is None:
        return [R.TRUSTED_VERIFIER_ATTESTATION_REQUIRED]
    if attestation.verifier not in TRUSTED_VERIFIERS or attestation not in _ISSUED_ATTESTATIONS:
        return [R.UNTRUSTED_ATTESTATION]
    reasons = []
    claims = (evidence.symbol, evidence.exchange, evidence.source, evidence.action_ref, evidence.version,
              evidence.action_type, evidence.lifecycle.value, evidence.source_document_sha256)
    facts = (attestation.symbol, attestation.exchange, attestation.source, attestation.action_ref, attestation.version,
             attestation.action_type, attestation.lifecycle, attestation.source_document_sha256)
    if claims != facts:
        reasons.append(R.ATTESTATION_MISMATCH)
    claimed_announced, claimed_available = announcement_clocks(evidence.announced, evidence.announcement_basis)
    if attestation.available_at is None:
        reasons.append(R.PUBLICATION_AVAILABILITY_UNVERIFIED)
    elif (attestation.announced_at, attestation.available_at) != (claimed_announced, claimed_available):
        reasons.append(R.ATTESTATION_MISMATCH)
    if attestation.ex_date is None:
        reasons.append(R.EX_DATE_UNVERIFIED)
    elif attestation.ex_date != evidence.ex_date:
        reasons.append(R.ATTESTATION_MISMATCH)
    for name in ("record_date", "ratio_from", "ratio_to", "cash_amount", "currency", "rights_price"):
        fact = getattr(attestation, name)
        if fact is not None and fact != getattr(evidence, name):
            reasons.append(R.ATTESTATION_MISMATCH)
    if attestation.prior_effect_disproved != evidence.prior_effect_disproved:
        # Claiming that an already-started action never took effect needs the verifier's own proof.
        reasons.append(R.ATTESTATION_MISMATCH)
    if not attestation.terms_verified:
        reasons.append(R.TERMS_UNVERIFIED)
    return reasons


def _details(evidence, state, reasons, extra=None):
    value = {"action_key": evidence.action_key, "action_ref": evidence.action_ref, "version": evidence.version,
             "revision_of": evidence.revision_of, "lifecycle": evidence.lifecycle.value, "evidence_state": state.value,
             "prior_effect_disproved": evidence.prior_effect_disproved and state != EvidenceState.UNVERIFIED,
             "adjustment_support": ADJUSTMENT_SUPPORT.get(evidence.action_type, "UNSUPPORTED_V1"),
             "payment_date": evidence.payment_date, "rights_price": evidence.rights_price,
             "unverified_reasons": list(reasons)}
    value.update(extra or {})
    return value


def _provenance(evidence, extra=None):
    value = {"source_category": evidence.source_category.value, "evidence_kind": evidence.evidence_kind.value,
             "source_reference": evidence.source_reference, "source_document_id": evidence.source_document_id,
             "source_document_sha256": evidence.source_document_sha256, "claims_provenance": evidence.provenance}
    value.update(extra or {})
    return value


def decide(evidence, *, now=None, attestation=None):
    """Convert evidence into a CorporateActionEvent. Hard failures raise CorporateActionError."""
    if isinstance(evidence, AttestedCorporateAction):
        evidence, attestation = evidence.evidence, evidence.attestation
    now = utc(now) if now is not None else utc(datetime.now(ZoneInfo("UTC")))
    _hard_checks(evidence, now)
    common = dict(record_date=evidence.record_date, ratio_from=evidence.ratio_from, ratio_to=evidence.ratio_to,
                  cash_amount=evidence.cash_amount, currency=evidence.currency, source_record_id=evidence.source_document_id)
    if evidence.evidence_kind == ActionEvidenceKind.CURRENT_SNAPSHOT:
        reasons = (R.CURRENT_SNAPSHOT_NOT_HISTORICAL,)
        state, status, clocks, provenance = (EvidenceState.CURRENT_ONLY_UNVERIFIED,
                                             VerificationStatus.CURRENT_ONLY_UNVERIFIED, {}, _provenance(evidence))
    else:
        reasons = list(_attestation_reasons(evidence, attestation))
        claimed_announced, claimed_available = (None, None)
        try:
            claimed_announced, claimed_available = announcement_clocks(evidence.announced, evidence.announcement_basis)
        except CorporateActionError:
            reasons.append(R.PUBLICATION_AVAILABILITY_UNVERIFIED)
        if claimed_available is not None and claimed_available > evidence.retrieved_at:
            reasons.append(R.PUBLISHED_AFTER_RETRIEVAL)
        reasons = tuple(dict.fromkeys(reasons))
        if set(reasons) & FATAL:
            # Claimed clocks are kept as evidence only; with no clocks the record is never replay-eligible.
            state, status, clocks = EvidenceState.UNVERIFIED, VerificationStatus.UNVERIFIED, {}
            provenance = _provenance(evidence, {"claimed_announced_at": claimed_announced.isoformat()
                                                if claimed_announced else None,
                                                "claimed_announcement_basis": evidence.announcement_basis.value})
        else:
            state = (EvidenceState.CANCELLED if evidence.lifecycle == Lifecycle.CANCELLED
                     else EvidenceState.VERIFIED_ANNOUNCEMENT if reasons else EvidenceState.VERIFIED_TERMS)
            status = VerificationStatus.VERIFIED_POINT_IN_TIME
            clocks = dict(announced_at=attestation.announced_at, observed_at=attestation.available_at,
                          available_at=attestation.available_at)
            provenance = _provenance(evidence, {
                "verification_basis": VERIFICATION_BASIS, "verifier": attestation.verifier,
                "verifier_version": attestation.verifier_version, "verified_source_type": attestation.source_type,
                "verifier_basis": attestation.basis, "announcement_basis": evidence.announcement_basis.value,
                "ex_date_status": "VERIFIED" if R.EX_DATE_UNVERIFIED not in reasons else "CLAIMED_UNVERIFIED",
                "terms_status": "VERIFIED" if R.TERMS_UNVERIFIED not in reasons else "CLAIMED_UNVERIFIED",
                "observed_at_semantics": "PUBLIC_OBSERVATION_AT_ATTESTED_PUBLICATION_NOT_RETRIEVAL_TIME"})
    try:
        record = CorporateActionEvent(evidence.symbol, evidence.exchange, evidence.source, evidence.action_id,
            evidence.action_type, evidence.ex_date, status, details_json=_details(evidence, state, reasons),
            provenance_json=provenance, warnings=tuple(reasons), **clocks, **common)
    except RecordValidationError as error:
        raise CorporateActionError(R.MALFORMED_SOURCE, error.reason) from None
    return CorporateActionDecision(record, state, tuple(reasons), evidence)


def plan_revisions(decisions, existing):
    """Verified revisions of one action must be explicit (revision_of) and strictly later; else CONFLICT."""
    accepted, rejected = [], []
    known = [r for r in existing if r.is_verified]
    for decision in decisions:
        record = decision.record
        if not record.is_verified:
            accepted.append(decision)
            continue
        info = details(record)
        key = action_key(record)
        same = [r for r in known if action_key(r) == key and r.action_id != record.action_id
                and details(r).get("evidence_state") != EvidenceState.VERIFIED_RECONCILIATION.value]
        target_version = info.get("revision_of")
        reason = None
        if target_version:
            targets = [r for r in same if details(r).get("version") == target_version]
            if not targets:
                reason = R.REVISION_TARGET_MISSING
            elif any(record.available_at <= t.available_at for t in targets):
                reason = R.REVISION_ORDER_INVALID
        elif same:
            reason = R.UNEXPLAINED_REVISION
        if not reason:
            earlier = [r for r in same if r.available_at < record.available_at]
            in_force = max(earlier, key=lambda r: (r.available_at, r.content_hash)) if earlier else None
            if erases_effective_history(record, in_force):
                reason = R.EFFECTIVE_HISTORY_REVISION
        if reason:
            rejected.append((reason, decision))
            continue
        accepted.append(decision)
        known.append(record)
    return accepted, rejected


@dataclass(frozen=True)
class PriceBasisCheck:
    expected_factor: float
    observed_ratio: float | None
    previous_close_bar: str | None
    ex_open_bar: str | None
    available_at: datetime | None
    reason: str | None


def price_basis_check(store, record, *, at, tolerance=PRICE_BASIS_TOLERANCE):
    """Compare ex-date open / previous close from verified bars with ratio_from/ratio_to."""
    expected = record.ratio_from / record.ratio_to
    bars = MarketArchive(store).latest_as_of(record.symbol, at)
    ex = [b for b in bars if b.event_date() == record.ex_date]
    before = [b for b in bars if b.event_date() < record.ex_date]
    if not ex or not before:
        return PriceBasisCheck(expected, None, None, None, None, R.RECONCILIATION_BARS_UNAVAILABLE)
    ex_bar, prev = ex[-1], before[-1]
    gap = date.fromisoformat(ex_bar.event_date()) - date.fromisoformat(prev.event_date())
    if gap > timedelta(days=MAX_PRE_EX_GAP_DAYS) or ex_bar.source != prev.source or ex_bar.price_basis != prev.price_basis:
        return PriceBasisCheck(expected, None, prev.content_hash, ex_bar.content_hash, None, R.RECONCILIATION_INCONCLUSIVE)
    observed = ex_bar.open / prev.close
    band = log(1 + tolerance)
    distance = abs(log(observed / expected))
    available = max(ex_bar.available_at, prev.available_at)
    if abs(log(expected)) <= 2 * band:
        reason = R.RECONCILIATION_INCONCLUSIVE
    elif distance <= band and distance < abs(log(observed)):
        reason = None
    else:
        reason = R.RECONCILIATION_CONTRADICTED
    return PriceBasisCheck(expected, observed, prev.content_hash, ex_bar.content_hash, available, reason)


def reconciled_revision(store, record, *, at):
    """New immutable VERIFIED_RECONCILIATION revision of a verified SPLIT/BONUS, or raise with the reason."""
    info = details(record)
    if record.action_type not in SHARE_COUNT_ACTIONS:
        raise CorporateActionError(R.RECONCILIATION_NOT_APPLICABLE, record.action_type)
    if not record.is_verified or info.get("evidence_state") != EvidenceState.VERIFIED_TERMS.value:
        raise CorporateActionError(R.RECONCILIATION_PREREQUISITE, info.get("evidence_state", "UNKNOWN"))
    check = price_basis_check(store, record, at=at)
    if check.reason:
        raise CorporateActionError(check.reason, f"expected {check.expected_factor:.6f} observed {check.observed_ratio}")
    available = max(record.available_at, check.available_at)
    reconciliation = {"basis": PRICE_BASIS_RECONCILIATION, "expected_factor": round(check.expected_factor, 10),
                      "observed_open_to_previous_close": round(check.observed_ratio, 10),
                      "tolerance": PRICE_BASIS_TOLERANCE, "previous_close_bar": check.previous_close_bar,
                      "ex_open_bar": check.ex_open_bar, "reconciles_action_id": record.action_id}
    new_details = dict(info, evidence_state=EvidenceState.VERIFIED_RECONCILIATION.value, reconciliation=reconciliation)
    return replace(record, action_id=f"{record.action_id}+{PRICE_BASIS_RECONCILIATION}", observed_at=available,
                   available_at=available, ingested_at=None, reconciliation_status="VERIFIED_RECONCILIATION",
                   reconciliation_source=PRICE_BASIS_RECONCILIATION, details_json=new_details)
