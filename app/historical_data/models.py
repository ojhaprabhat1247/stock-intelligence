"""Provider-neutral immutable historical archive contracts.

Availability is an attested clock carried by each record. It is never derived
from a candle date, period end, meeting date, ingestion time or download time.
"""
from dataclasses import asdict, dataclass, fields
from datetime import date, datetime
from enum import Enum
import json
from math import isfinite
import re
from typing import ClassVar

import pandas as pd

from app.backtesting.models import canonical, digest, plain, utc
from app.fundamentals.models import FinancialPeriod

SCHEMA_VERSION = "historical-archive-v1.0"
SYMBOL_PATTERN = re.compile(r"\^?[A-Z0-9][A-Z0-9&_.-]{0,39}")


class VerificationStatus(str, Enum):
    VERIFIED_POINT_IN_TIME = "VERIFIED_POINT_IN_TIME"
    CURRENT_ONLY_UNVERIFIED = "CURRENT_ONLY_UNVERIFIED"
    UNVERIFIED = "UNVERIFIED"


class RecordType(str, Enum):
    BAR = "bar_version"
    FUNDAMENTAL = "fundamental_revision"
    CORPORATE_ACTION = "corporate_action"
    UNIVERSE = "universe_snapshot"
    SECTOR = "sector_snapshot"


class SurvivorshipStatus(str, Enum):
    SURVIVORSHIP_FREE_VERIFIED = "SURVIVORSHIP_FREE_VERIFIED"
    DELISTING_COVERAGE_UNVERIFIED = "DELISTING_COVERAGE_UNVERIFIED"
    NOT_SURVIVORSHIP_FREE = "NOT_SURVIVORSHIP_FREE"


class Reason:
    BARS_UNVERIFIED = "HISTORICAL_BAR_VERSIONS_UNVERIFIED"
    BARS_UNAVAILABLE = "BAR_ARCHIVE_UNAVAILABLE"
    FUNDAMENTALS_UNAVAILABLE = "HISTORICAL_FUNDAMENTALS_UNAVAILABLE"
    CONFLICTING_REVISION = "CONFLICTING_FINANCIAL_REVISION"
    MEMBERSHIP_REQUIRED = "VERIFIED_MEMBERSHIP_SNAPSHOT_REQUIRED"
    RECONCILIATION_UNVERIFIED = "CORPORATE_ACTION_RECONCILIATION_UNVERIFIED"
    SECTOR_UNAVAILABLE = "HISTORICAL_SECTOR_CLASSIFICATION_UNAVAILABLE"
    MALFORMED_TIMESTAMP = "MALFORMED_TIMESTAMP"
    IMPOSSIBLE_OHLC = "IMPOSSIBLE_OHLC"
    OBSERVED_AFTER_AVAILABLE = "OBSERVED_AFTER_AVAILABLE"
    FUTURE_DATED_AVAILABILITY = "FUTURE_DATED_AVAILABILITY"
    AVAILABLE_BEFORE_EVENT = "AVAILABLE_BEFORE_EVENT"
    CONFLICTING_EQUAL_VERSION = "CONFLICTING_EQUAL_VERSION"
    DUPLICATE_IDENTITY_CONFLICT = "DUPLICATE_IDENTITY_CONFLICT"
    INCONSISTENT_IDENTITY = "INCONSISTENT_SYMBOL_EXCHANGE_IDENTITY"
    IMPOSSIBLE_REVISION_ORDER = "IMPOSSIBLE_REVISION_ORDERING"
    UNVERIFIABLE_BACKDATED = "UNVERIFIABLE_BACKDATED_CURRENT_DATA"
    MISSING_PROVENANCE = "MISSING_SOURCE_PROVENANCE"
    INVALID_RECORD = "INVALID_RECORD"
    NOT_ARCHIVE_RECORD = "CURRENT_ANALYSIS_NOT_ARCHIVED_HISTORY"
    SOURCE_MISMATCH = "INGESTION_SOURCE_MISMATCH"


class RecordValidationError(ValueError):
    def __init__(self, reason, detail=""):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


def _timestamp(value, name):
    if value is None:
        return None
    try:
        stamp = utc(value)
        return datetime.fromisoformat(stamp.isoformat())
    except (ValueError, TypeError, AttributeError):
        raise RecordValidationError(Reason.MALFORMED_TIMESTAMP, name) from None


def _day(value, name, required=True):
    if value is None and not required:
        return None
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    raise RecordValidationError(Reason.MALFORMED_TIMESTAMP, name)


def _number(value, name):
    if value is None:
        return None
    if isinstance(value, bool):
        raise RecordValidationError(Reason.INVALID_RECORD, name)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise RecordValidationError(Reason.INVALID_RECORD, name) from None
    return number if isfinite(number) else None


def _json(value, name):
    try:
        loaded = json.loads(value) if isinstance(value, str) else value
        if not isinstance(loaded, dict):
            raise TypeError
        return canonical(loaded)
    except (TypeError, ValueError):
        raise RecordValidationError(Reason.INVALID_RECORD, name) from None


class ArchiveRecordMixin:
    """Shared normalization, identity and hashing for frozen archive records.

    content_hash deliberately excludes ingested_at: identical content retrieved
    at a different time has the same content version.
    """
    RECORD_TYPE: ClassVar[RecordType]
    TIME_FIELDS: ClassVar[tuple] = ()
    DATE_FIELDS: ClassVar[tuple] = ()
    OPTIONAL_DATE_FIELDS: ClassVar[tuple] = ()
    NUMBER_FIELDS: ClassVar[tuple] = ()
    JSON_FIELDS: ClassVar[tuple] = ("provenance_json",)
    TUPLE_FIELDS: ClassVar[tuple] = ("warnings",)
    TEXT_FIELDS: ClassVar[tuple] = ("exchange", "source")

    def _normalize(self):
        put = lambda name, value: object.__setattr__(self, name, value)
        for name in self.TIME_FIELDS:
            put(name, _timestamp(getattr(self, name), name))
        for name in self.DATE_FIELDS:
            put(name, _day(getattr(self, name), name))
        for name in self.OPTIONAL_DATE_FIELDS:
            put(name, _day(getattr(self, name), name, required=False))
        for name in self.NUMBER_FIELDS:
            put(name, _number(getattr(self, name), name))
        for name in self.JSON_FIELDS:
            put(name, _json(getattr(self, name), name))
        for name in self.TUPLE_FIELDS:
            value = getattr(self, name)
            if isinstance(value, str) or not all(isinstance(v, str) for v in value):
                raise RecordValidationError(Reason.INVALID_RECORD, name)
            put(name, tuple(value))
        for name in self.TEXT_FIELDS:
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise RecordValidationError(Reason.MISSING_PROVENANCE if name == "source" else Reason.INVALID_RECORD, name)
            put(name, value.strip().upper() if name == "exchange" else value.strip())
        if hasattr(self, "symbol"):
            symbol = self.symbol.strip().upper() if isinstance(self.symbol, str) else ""
            if not SYMBOL_PATTERN.fullmatch(symbol):
                raise RecordValidationError(Reason.INCONSISTENT_IDENTITY, "symbol")
            put("symbol", symbol)
        try:
            put("verification_status", VerificationStatus(self.verification_status))
        except ValueError:
            raise RecordValidationError(Reason.INVALID_RECORD, "verification_status") from None
        if self.schema_version != SCHEMA_VERSION:
            raise RecordValidationError(Reason.INVALID_RECORD, "schema_version")

    @property
    def is_verified(self):
        return self.verification_status == VerificationStatus.VERIFIED_POINT_IN_TIME

    @property
    def provenance(self):
        return json.loads(self.provenance_json)

    def eligible_at(self, at):
        """The causal rule: verified and observed_at <= available_at <= T."""
        at = utc(at)
        return (self.is_verified and self.observed_at is not None and self.available_at is not None
                and self.observed_at <= self.available_at <= at)

    def to_dict(self):
        return {"record_type": self.RECORD_TYPE.value, **plain(asdict(self))}

    @property
    def content_hash(self):
        value = self.to_dict()
        value.pop("ingested_at", None)
        return digest(value)

    @classmethod
    def from_dict(cls, raw):
        if not isinstance(raw, dict):
            raise RecordValidationError(Reason.NOT_ARCHIVE_RECORD, type(raw).__name__)
        raw = dict(raw)
        if raw.pop("record_type", cls.RECORD_TYPE.value) != cls.RECORD_TYPE.value:
            raise RecordValidationError(Reason.INVALID_RECORD, "record_type")
        names = {f.name for f in fields(cls)}
        if set(raw) - names:
            raise RecordValidationError(Reason.INVALID_RECORD, ",".join(sorted(set(raw) - names)))
        for name in cls.TUPLE_FIELDS:
            if isinstance(raw.get(name), list):
                raw[name] = tuple(raw[name])
        try:
            return cls(**raw)
        except TypeError as error:
            raise RecordValidationError(Reason.INVALID_RECORD, str(error)) from None


def _event_time(value):
    try:
        if value is None or isinstance(value, bool):
            raise ValueError
        return pd.Timestamp(value).isoformat()
    except (ValueError, TypeError):
        raise RecordValidationError(Reason.MALFORMED_TIMESTAMP, "event_time") from None


@dataclass(frozen=True)
class HistoricalBarVersion(ArchiveRecordMixin):
    """One observed version of one candle. Event time is not availability."""
    symbol: str
    exchange: str
    source: str
    interval: str
    event_time: str
    open: float | None
    high: float | None
    low: float | None
    close: float | None
    volume: float | None
    version: str
    verification_status: VerificationStatus
    observed_at: datetime | None = None
    available_at: datetime | None = None
    ingested_at: datetime | None = None
    price_basis: str = "UNVERIFIED"
    comparable_prices_verified: bool = False
    source_record_id: str | None = None
    provenance_json: str = "{}"
    warnings: tuple[str, ...] = ()
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[RecordType] = RecordType.BAR
    TIME_FIELDS: ClassVar[tuple] = ("observed_at", "available_at", "ingested_at")
    NUMBER_FIELDS: ClassVar[tuple] = ("open", "high", "low", "close", "volume")
    TEXT_FIELDS: ClassVar[tuple] = ("exchange", "source", "version", "price_basis")

    def __post_init__(self):
        from app.technical_v2.bars import MINUTES
        self._normalize()
        object.__setattr__(self, "event_time", _event_time(self.event_time))
        if self.interval not in {"1d", *MINUTES} or type(self.comparable_prices_verified) is not bool:
            raise RecordValidationError(Reason.INVALID_RECORD, "interval")

    @property
    def partition_key(self):
        return self.symbol

    def identity(self):
        return (self.symbol, self.source, self.interval, self.event_time, self.version)

    def vintage_key(self):
        return (self.symbol, self.source, self.interval, self.event_time, self.available_at)

    def values(self):
        return (self.open, self.high, self.low, self.close, self.volume)

    def event_date(self):
        return self.event_time[:10]


FINANCIAL_VALUE_FIELDS = tuple(f.name for f in fields(FinancialPeriod) if f.name not in {"period", "metadata"})
EPS_METADATA_FIELDS = ("eps_verified", "eps_kind", "eps_scope", "eps_comparable_basis")
REVISION_KINDS = ("ORIGINAL", "CORRECTED", "REVISED")
PERIOD_TYPES = ("ANNUAL", "QUARTERLY")


@dataclass(frozen=True)
class HistoricalFundamentalRevision(ArchiveRecordMixin):
    """One filed version of one financial period, never a computed analysis."""
    symbol: str
    exchange: str
    source: str
    period: str
    period_type: str
    period_start: str
    period_end: str
    revision_id: str
    revision_kind: str
    reporting_basis: str
    currency: str
    source_url: str | None
    values_json: str
    verification_status: VerificationStatus
    availability_basis: str = "UNVERIFIED"
    published_at: datetime | None = None
    revised_at: datetime | None = None
    observed_at: datetime | None = None
    available_at: datetime | None = None
    ingested_at: datetime | None = None
    eps_metadata_json: str = "{}"
    company_type: str = "UNKNOWN"
    company_type_source: str | None = None
    company_type_available_at: datetime | None = None
    source_record_id: str | None = None
    source_content_hash: str | None = None
    provenance_json: str = "{}"
    warnings: tuple[str, ...] = ()
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[RecordType] = RecordType.FUNDAMENTAL
    TIME_FIELDS: ClassVar[tuple] = ("published_at", "revised_at", "observed_at", "available_at",
                                    "ingested_at", "company_type_available_at")
    DATE_FIELDS: ClassVar[tuple] = ("period_start", "period_end")
    JSON_FIELDS: ClassVar[tuple] = ("provenance_json", "values_json", "eps_metadata_json")
    TEXT_FIELDS: ClassVar[tuple] = ("exchange", "source", "period", "revision_id", "reporting_basis",
                                    "currency", "availability_basis")

    def __post_init__(self):
        from app.fundamentals.models import CompanyFinancialType
        self._normalize()
        values = json.loads(self.values_json)
        if set(values) - set(FINANCIAL_VALUE_FIELDS):
            raise RecordValidationError(Reason.INVALID_RECORD, "values_json")
        for key, value in values.items():
            if not key.endswith("_provenance"):
                values[key] = _number(value, key)
            elif value is not None and not isinstance(value, str):
                raise RecordValidationError(Reason.INVALID_RECORD, key)
        object.__setattr__(self, "values_json", canonical(values))
        if set(json.loads(self.eps_metadata_json)) - set(EPS_METADATA_FIELDS):
            raise RecordValidationError(Reason.INVALID_RECORD, "eps_metadata_json")
        object.__setattr__(self, "reporting_basis", self.reporting_basis.upper())
        try:
            CompanyFinancialType(self.company_type)
        except ValueError:
            raise RecordValidationError(Reason.INVALID_RECORD, "company_type") from None
        if self.period_type not in PERIOD_TYPES or self.revision_kind not in REVISION_KINDS:
            raise RecordValidationError(Reason.INVALID_RECORD, "period_type/revision_kind")

    @property
    def partition_key(self):
        return self.symbol

    def identity(self):
        return (self.symbol, self.source, self.period_type, self.period, self.reporting_basis, self.revision_id)

    def period_key(self):
        return (self.symbol, self.source, self.period_type, self.period, self.reporting_basis)

    def values(self):
        return json.loads(self.values_json)

    def event_date(self):
        return self.period_end

    def to_financial_period(self):
        """Rebuild the existing FinancialPeriod contract with revision metadata."""
        metadata = {"period_start": self.period_start, "period_end": self.period_end,
            "available_at": self.available_at, "observed_at": self.observed_at,
            "availability_basis": self.availability_basis, "reporting_basis": self.reporting_basis,
            "source_url": self.source_url, "currency": self.currency,
            "historical_version_available": self.is_verified, "revision_id": self.revision_id,
            **json.loads(self.eps_metadata_json)}
        return FinancialPeriod(self.period, **self.values(), metadata=metadata)


CORPORATE_ACTION_TYPES = ("SPLIT", "BONUS", "RIGHTS", "DIVIDEND", "MERGER", "DEMERGER")
RECONCILIATION_STATES = ("UNRECONCILED", "VERIFIED_RECONCILIATION")


@dataclass(frozen=True)
class CorporateActionEvent(ArchiveRecordMixin):
    """Announced action. ratio_from old shares become ratio_to shares."""
    symbol: str
    exchange: str
    source: str
    action_id: str
    action_type: str
    ex_date: str
    verification_status: VerificationStatus
    announced_at: datetime | None = None
    observed_at: datetime | None = None
    available_at: datetime | None = None
    ingested_at: datetime | None = None
    record_date: str | None = None
    effective_date: str | None = None
    ratio_from: float | None = None
    ratio_to: float | None = None
    cash_amount: float | None = None
    currency: str | None = None
    details_json: str = "{}"
    reconciliation_status: str = "UNRECONCILED"
    reconciliation_source: str | None = None
    source_record_id: str | None = None
    provenance_json: str = "{}"
    warnings: tuple[str, ...] = ()
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[RecordType] = RecordType.CORPORATE_ACTION
    TIME_FIELDS: ClassVar[tuple] = ("announced_at", "observed_at", "available_at", "ingested_at")
    DATE_FIELDS: ClassVar[tuple] = ("ex_date",)
    OPTIONAL_DATE_FIELDS: ClassVar[tuple] = ("record_date", "effective_date")
    NUMBER_FIELDS: ClassVar[tuple] = ("ratio_from", "ratio_to", "cash_amount")
    JSON_FIELDS: ClassVar[tuple] = ("provenance_json", "details_json")
    TEXT_FIELDS: ClassVar[tuple] = ("exchange", "source", "action_id", "action_type", "reconciliation_status")

    def __post_init__(self):
        self._normalize()
        object.__setattr__(self, "action_type", self.action_type.upper())
        if self.action_type not in CORPORATE_ACTION_TYPES or self.reconciliation_status not in RECONCILIATION_STATES:
            raise RecordValidationError(Reason.INVALID_RECORD, "action_type/reconciliation_status")

    @property
    def partition_key(self):
        return self.symbol

    def identity(self):
        return (self.symbol, self.source, self.action_id)

    def event_date(self):
        return self.ex_date


@dataclass(frozen=True)
class HistoricalUniverseSnapshot(ArchiveRecordMixin):
    """Membership of a named universe as of a date, as known at available_at."""
    universe_id: str
    exchange: str
    source: str
    version: str
    symbols: tuple[str, ...]
    membership_as_of: datetime
    survivorship_status: SurvivorshipStatus
    includes_delisted: bool
    verification_status: VerificationStatus
    observed_at: datetime | None = None
    available_at: datetime | None = None
    valid_until: datetime | None = None
    ingested_at: datetime | None = None
    delisted_symbols: tuple[str, ...] = ()
    provenance_json: str = "{}"
    warnings: tuple[str, ...] = ()
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[RecordType] = RecordType.UNIVERSE
    TIME_FIELDS: ClassVar[tuple] = ("membership_as_of", "observed_at", "available_at", "valid_until", "ingested_at")
    TUPLE_FIELDS: ClassVar[tuple] = ("warnings", "symbols", "delisted_symbols")
    TEXT_FIELDS: ClassVar[tuple] = ("exchange", "source", "version", "universe_id")

    def __post_init__(self):
        self._normalize()
        if self.membership_as_of is None or type(self.includes_delisted) is not bool:
            raise RecordValidationError(Reason.INVALID_RECORD, "membership_as_of/includes_delisted")
        for name in ("symbols", "delisted_symbols"):
            values = tuple(sorted({s.strip().upper() for s in getattr(self, name)}))
            if any(not SYMBOL_PATTERN.fullmatch(s) for s in values):
                raise RecordValidationError(Reason.INCONSISTENT_IDENTITY, name)
            object.__setattr__(self, name, values)
        try:
            object.__setattr__(self, "survivorship_status", SurvivorshipStatus(self.survivorship_status))
        except ValueError:
            raise RecordValidationError(Reason.INVALID_RECORD, "survivorship_status") from None

    @property
    def partition_key(self):
        return self.universe_id

    def identity(self):
        return (self.universe_id, self.source, self.version)

    def event_date(self):
        return self.membership_as_of.date().isoformat()


@dataclass(frozen=True)
class HistoricalSectorSnapshot(ArchiveRecordMixin):
    """A sector classification effective from valid_from, known at available_at."""
    symbol: str
    exchange: str
    source: str
    scheme: str
    version: str
    sector_id: str
    valid_from: datetime
    verification_status: VerificationStatus
    sector_name: str | None = None
    benchmark: str | None = None
    observed_at: datetime | None = None
    available_at: datetime | None = None
    valid_until: datetime | None = None
    ingested_at: datetime | None = None
    provenance_json: str = "{}"
    warnings: tuple[str, ...] = ()
    schema_version: str = SCHEMA_VERSION

    RECORD_TYPE: ClassVar[RecordType] = RecordType.SECTOR
    TIME_FIELDS: ClassVar[tuple] = ("valid_from", "observed_at", "available_at", "valid_until", "ingested_at")
    TEXT_FIELDS: ClassVar[tuple] = ("exchange", "source", "scheme", "version", "sector_id")

    def __post_init__(self):
        self._normalize()
        if self.valid_from is None:
            raise RecordValidationError(Reason.MALFORMED_TIMESTAMP, "valid_from")

    @property
    def partition_key(self):
        return self.symbol

    def identity(self):
        return (self.symbol, self.source, self.scheme, self.version)

    def event_date(self):
        return self.valid_from.date().isoformat()


RECORD_CLASSES = {cls.RECORD_TYPE: cls for cls in (HistoricalBarVersion, HistoricalFundamentalRevision,
    CorporateActionEvent, HistoricalUniverseSnapshot, HistoricalSectorSnapshot)}


@dataclass(frozen=True)
class DataVintage:
    """Identity of one stored record version within the archive."""
    record_type: RecordType
    partition_key: str
    identity: tuple
    content_hash: str
    verification_status: VerificationStatus
    available_at: datetime | None

    @classmethod
    def of(cls, record):
        return cls(record.RECORD_TYPE, record.partition_key, record.identity(), record.content_hash,
                   record.verification_status, getattr(record, "available_at", None))


ArchiveRecordIdentity = DataVintage
