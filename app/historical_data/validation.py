"""Ingestion validation. Ambiguous evidence is rejected, never repaired."""
from zoneinfo import ZoneInfo

from .models import (CorporateActionEvent, HistoricalBarVersion, HistoricalFundamentalRevision,
                     HistoricalSectorSnapshot, HistoricalUniverseSnapshot, Reason, SurvivorshipStatus,
                     VerificationStatus)

VERIFIED_FILING_BASES = {"NSE_EXCHANGE_DISCLOSURE", "VERIFIED_PUBLICATION"}
EXCHANGE_TIMEZONE = ZoneInfo("Asia/Kolkata")


def _local_date(stamp):
    return stamp.astimezone(EXCHANGE_TIMEZONE).date().isoformat()


def _clocks(record, now):
    reasons = []
    observed, available = record.observed_at, record.available_at
    if observed is not None and available is not None and observed > available:
        reasons.append(Reason.OBSERVED_AFTER_AVAILABLE)
    if any(t is not None and t > now for t in (observed, available)):
        reasons.append(Reason.FUTURE_DATED_AVAILABILITY)
    if record.is_verified and (observed is None or available is None
                               or not record.provenance.get("verification_basis")):
        # A verified claim must carry real clocks and say how they were proven.
        reasons.append(Reason.UNVERIFIABLE_BACKDATED)
    return reasons


def impossible_ohlc(record):
    o, h, l, c, v = record.values()
    if any(x is None or x <= 0 for x in (o, h, l, c)):
        return True
    return l > min(o, c) or h < max(o, c) or l > h or (v is not None and v < 0)


def validate_bar(record, now):
    reasons = _clocks(record, now)
    if impossible_ohlc(record):
        reasons.append(Reason.IMPOSSIBLE_OHLC)
    if record.available_at is not None and _local_date(record.available_at) < record.event_date():
        reasons.append(Reason.AVAILABLE_BEFORE_EVENT)
    if record.comparable_prices_verified and not record.is_verified:
        reasons.append(Reason.UNVERIFIABLE_BACKDATED)
    return reasons


def validate_revision(record, now):
    reasons = _clocks(record, now)
    if record.period_start >= record.period_end:
        reasons.append(Reason.INVALID_RECORD)
    if record.available_at is not None and _local_date(record.available_at) < record.period_end:
        reasons.append(Reason.AVAILABLE_BEFORE_EVENT)
    if record.is_verified:
        if not record.source_url:
            reasons.append(Reason.MISSING_PROVENANCE)
        if record.availability_basis not in VERIFIED_FILING_BASES or record.published_at is None:
            reasons.append(Reason.UNVERIFIABLE_BACKDATED)
    published, revised, available = record.published_at, record.revised_at, record.available_at
    if published and available and published > available:
        reasons.append(Reason.IMPOSSIBLE_REVISION_ORDER)
    if record.revision_kind == "ORIGINAL" and revised is not None:
        reasons.append(Reason.IMPOSSIBLE_REVISION_ORDER)
    if record.revision_kind != "ORIGINAL" and record.is_verified and revised is None:
        reasons.append(Reason.UNVERIFIABLE_BACKDATED)
    if revised and ((published and revised < published) or (available and revised > available)):
        reasons.append(Reason.IMPOSSIBLE_REVISION_ORDER)
    if record.company_type != "UNKNOWN" and (not record.company_type_source or record.company_type_available_at is None):
        reasons.append(Reason.MISSING_PROVENANCE)
    return reasons


def validate_corporate_action(record, now):
    reasons = _clocks(record, now)
    if record.action_type in {"SPLIT", "BONUS"} and not (record.ratio_from and record.ratio_to
            and record.ratio_from > 0 and record.ratio_to > 0):
        reasons.append(Reason.INVALID_RECORD)
    if record.announced_at and record.available_at and record.announced_at > record.available_at:
        reasons.append(Reason.OBSERVED_AFTER_AVAILABLE)
    if record.reconciliation_status == "VERIFIED_RECONCILIATION" and (
            not record.is_verified or not record.reconciliation_source):
        reasons.append(Reason.RECONCILIATION_UNVERIFIED)
    return reasons


def validate_universe(record, now):
    reasons = _clocks(record, now)
    if not record.symbols:
        reasons.append(Reason.INVALID_RECORD)
    if record.valid_until is not None and record.valid_until <= record.membership_as_of:
        reasons.append(Reason.INVALID_RECORD)
    if record.survivorship_status == SurvivorshipStatus.SURVIVORSHIP_FREE_VERIFIED and not (
            record.is_verified and record.includes_delisted):
        reasons.append(Reason.UNVERIFIABLE_BACKDATED)
    if record.verification_status == VerificationStatus.CURRENT_ONLY_UNVERIFIED and (
            record.survivorship_status != SurvivorshipStatus.NOT_SURVIVORSHIP_FREE):
        reasons.append(Reason.UNVERIFIABLE_BACKDATED)
    if record.delisted_symbols and not record.includes_delisted:
        reasons.append(Reason.INVALID_RECORD)
    return reasons


def validate_sector(record, now):
    reasons = _clocks(record, now)
    if record.valid_until is not None and record.valid_until <= record.valid_from:
        reasons.append(Reason.INVALID_RECORD)
    return reasons


VALIDATORS = {HistoricalBarVersion: validate_bar, HistoricalFundamentalRevision: validate_revision,
    CorporateActionEvent: validate_corporate_action, HistoricalUniverseSnapshot: validate_universe,
    HistoricalSectorSnapshot: validate_sector}


def validate(record, now):
    return tuple(dict.fromkeys(VALIDATORS[type(record)](record, now)))


def _revision_conflict(record, prior):
    same_period = [p for p in prior if p.period_key() == record.period_key()]
    for other in same_period:
        if other.identity() == record.identity():
            return Reason.DUPLICATE_IDENTITY_CONFLICT
        if (other.available_at is not None and other.available_at == record.available_at
                and other.values_json != record.values_json):
            return Reason.CONFLICTING_REVISION
    originals = [p for p in same_period if p.revision_kind == "ORIGINAL"]
    if record.revision_kind == "ORIGINAL":
        if originals:
            return Reason.IMPOSSIBLE_REVISION_ORDER
        later = [p for p in same_period if p.available_at and record.available_at and p.available_at <= record.available_at]
        if later:
            return Reason.IMPOSSIBLE_REVISION_ORDER
    elif originals and record.available_at and originals[0].available_at and record.available_at <= originals[0].available_at:
        return Reason.IMPOSSIBLE_REVISION_ORDER
    return None


def find_conflict(record, prior):
    """Reason the record conflicts with already stored/accepted records, or None."""
    if any(p.exchange != record.exchange for p in prior):
        return Reason.INCONSISTENT_IDENTITY
    if isinstance(record, HistoricalFundamentalRevision):
        return _revision_conflict(record, prior)
    for other in prior:
        if other.identity() == record.identity():
            return Reason.CONFLICTING_EQUAL_VERSION if isinstance(record, HistoricalBarVersion) else Reason.DUPLICATE_IDENTITY_CONFLICT
        if isinstance(record, HistoricalBarVersion):
            if (record.available_at is not None and other.vintage_key() == record.vintage_key()
                    and other.values() != record.values()):
                return Reason.CONFLICTING_EQUAL_VERSION
        elif isinstance(record, HistoricalUniverseSnapshot):
            if (record.available_at is not None and other.available_at == record.available_at
                    and other.membership_as_of == record.membership_as_of and other.symbols != record.symbols):
                return Reason.CONFLICTING_EQUAL_VERSION
        elif isinstance(record, HistoricalSectorSnapshot):
            if (record.available_at is not None and other.scheme == record.scheme
                    and other.available_at == record.available_at and other.valid_from == record.valid_from
                    and other.sector_id != record.sector_id):
                return Reason.CONFLICTING_EQUAL_VERSION
    return None
