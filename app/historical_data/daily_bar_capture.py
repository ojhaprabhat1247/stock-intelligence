"""Forward capture of completed daily bars into the existing historical archive.

A captured bar is VERIFIED_POINT_IN_TIME only because this system observed it
in real time: the provider row for the latest completed exchange session,
fetched after that session's calendar close plus a settlement delay and before
the next session opens. observed_at is the fetch-completion clock and
available_at the verification-completion clock; neither is ever set to the
exchange close. Anything else (old sessions, backfills, current downloads)
stays CURRENT_ONLY via bars_from_current_download and is never promoted here.
"""
from dataclasses import asdict, dataclass, fields
from datetime import date, datetime, timedelta, timezone
from enum import Enum
import json
from pathlib import Path
from typing import Callable, Protocol
from zoneinfo import ZoneInfo

import pandas as pd

from app.backtesting.models import canonical, digest, plain, utc
from app.data.calendar_service import get_calendar, get_next_trading_day, get_special_session, is_trading_day
from app.data.market_clock import get_expected_trading_date
from app.technical_v2.bars import session_bounds
from .manifests import code_version
from .market_archive import MarketArchive
from .models import SYMBOL_PATTERN, HistoricalBarVersion, RecordType, VerificationStatus
from .store import ArchiveCorruptionError, atomic_write
from .validation import impossible_ohlc

CAPTURE_SCHEMA_VERSION = "daily-bar-capture-v1.0"
IST = ZoneInfo("Asia/Kolkata")
# Trust-policy minimum between the verified session close and the start of a verified capture.
MIN_VERIFIED_SETTLEMENT_DELAY = timedelta(minutes=60)
SETTLEMENT_DELAY = MIN_VERIFIED_SETTLEMENT_DELAY
# Absolute rupee tolerance for formatting/rounding differences between providers only.
PRICE_TOLERANCE = 0.01
PRICE_FIELDS = ("open", "high", "low", "close")
VALUE_FIELDS = PRICE_FIELDS + ("volume",)
VERIFICATION_BASIS = "FORWARD_CAPTURE_LATEST_COMPLETED_SESSION_AFTER_VERIFIED_CLOSE"
DEFAULT_BENCHMARKS = frozenset({"^NSEI"})


def utc_now():
    return datetime.now(timezone.utc)


class Outcome(str, Enum):
    ARCHIVED = "ARCHIVED"
    DUPLICATE = "DUPLICATE"
    REJECTED = "REJECTED"
    UNAVAILABLE = "UNAVAILABLE"
    CONFLICT = "CONFLICT"


class CaptureReason:
    ARCHIVED = "ARCHIVED_VERIFIED_FORWARD_CAPTURE"
    DUPLICATE = "IDENTICAL_CAPTURE_ALREADY_ARCHIVED"
    CALENDAR_UNAVAILABLE = "CALENDAR_UNAVAILABLE"
    CALENDAR_UNVERIFIED = "CALENDAR_UNVERIFIED"
    SPECIAL_SESSION_UNSCHEDULED = "SPECIAL_SESSION_TIMING_UNRESOLVED"
    NON_TRADING_DAY = "NON_TRADING_DAY"
    SESSION_NOT_COMPLETED = "SESSION_NOT_COMPLETED"
    NOT_LATEST_SESSION = "SESSION_NOT_LATEST_COMPLETED"
    CAPTURE_WINDOW_EXPIRED = "CAPTURE_WINDOW_EXPIRED_NEXT_SESSION_OPENED"
    ARCHIVE_CORRUPT = "ARCHIVE_CORRUPTION_DETECTED"
    PROVIDER_AUTH_UNAVAILABLE = "PROVIDER_AUTH_UNAVAILABLE"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    PROVIDER_CONVENTION_UNKNOWN = "PROVIDER_TIMESTAMP_CONVENTION_UNKNOWN"
    PROVIDER_WIDE_FAILURE = "PROVIDER_WIDE_FAILURE"
    INSTRUMENT_UNMAPPED = "INSTRUMENT_MAPPING_UNAVAILABLE"
    INVALID_SYMBOL = "INVALID_SYMBOL"
    NO_SESSION_ROW = "NO_COMPLETED_SESSION_ROW"
    STALE_RESPONSE = "STALE_PROVIDER_RESPONSE"
    FUTURE_ROW = "PROVIDER_ROW_AFTER_EXPECTED_SESSION"
    AMBIGUOUS_TIMESTAMP = "AMBIGUOUS_DAILY_TIMESTAMP"
    AMBIGUOUS_ROWS = "AMBIGUOUS_DUPLICATE_SESSION_ROWS"
    INCOMPLETE_OHLC = "INCOMPLETE_OHLC"
    IMPOSSIBLE_OHLC = "IMPOSSIBLE_OHLC"
    CLOCK_INVALID = "CAPTURE_CLOCK_INVALID"
    PROVIDER_DISAGREEMENT = "PROVIDER_DISAGREEMENT"
    CORROBORATION_UNAVAILABLE = "CORROBORATION_UNAVAILABLE"
    VERSION_CONFLICT = "SAME_VERSION_DIFFERENT_VALUES"
    ARCHIVE_REJECTED = "ARCHIVE_INGESTION_REJECTED"
    INTERNAL_ERROR = "CAPTURE_INTERNAL_ERROR"


class CaptureUnavailable(Exception):
    """Raised by adapters with a reason code only; provider messages are never persisted."""

    def __init__(self, reason, *, systemic=False):
        super().__init__(reason)
        self.reason = reason
        self.systemic = systemic


class SystemicFailure(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class ProviderObservation:
    """One provider response: raw daily rows plus our own acquisition clocks."""
    provider: str
    symbol: str
    provider_symbol: str
    instrument_identity: str | None
    rows: tuple  # dicts: raw_timestamp, open, high, low, close, volume
    fetch_started_at: datetime
    fetched_at: datetime
    data_version: str | None = None
    provenance_json: str = "{}"


class CompletedDailyBarProvider(Protocol):
    name: str

    def preflight(self) -> None: ...

    def fetch(self, symbol: str, exchange: str, session_date: date, clock: Callable[[], datetime]) -> ProviderObservation: ...


def _number(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return None if pd.isna(value) else value


class MarketDataProviderAdapter:
    """Adapts an existing MarketDataProvider (Yahoo, Angel One, ...) to the capture contract.

    Benchmarks are captured only for explicitly mapped index tickers; nothing is guessed.
    """

    def __init__(self, provider, *, name=None, benchmarks=DEFAULT_BENCHMARKS, lookback="5d"):
        self.provider = provider
        self.name = (name or provider.name).strip().upper()
        self.benchmarks = frozenset(benchmarks)
        self.lookback = lookback

    def preflight(self):
        if self.provider.timestamp_convention("1d") != "SESSION_DATE":
            raise CaptureUnavailable(CaptureReason.PROVIDER_CONVENTION_UNKNOWN, systemic=True)
        authenticate = getattr(self.provider, "_ensure_authenticated", None)
        if authenticate is not None:
            try:
                authenticate()
            except Exception:
                raise CaptureUnavailable(CaptureReason.PROVIDER_AUTH_UNAVAILABLE, systemic=True) from None

    def ticker(self, symbol, exchange):
        if symbol.startswith("^"):
            if symbol not in self.benchmarks:
                raise CaptureUnavailable(CaptureReason.INSTRUMENT_UNMAPPED)
            return symbol
        from app.data.market_data import build_ticker
        return build_ticker(symbol, exchange)

    def fetch(self, symbol, exchange, session_date, clock):
        ticker = self.ticker(symbol, exchange)
        started = clock()
        try:
            frame = self.provider.get_ohlcv(ticker, period=self.lookback, interval="1d")
        except Exception:
            raise CaptureUnavailable(CaptureReason.PROVIDER_UNAVAILABLE) from None
        fetched = clock()
        rows = []
        if isinstance(frame, pd.DataFrame) and not frame.empty:
            frame = frame.copy()
            if isinstance(frame.columns, pd.MultiIndex):
                frame.columns = frame.columns.get_level_values(0)
            for index, row in frame.iterrows():
                rows.append({"raw_timestamp": pd.Timestamp(index).isoformat(),
                             **{k: _number(row.get(k.capitalize())) for k in VALUE_FIELDS}})
        provenance = {"adapter": "MARKET_DATA_PROVIDER", "provider_class": type(self.provider).__name__,
                      "lookback": self.lookback, "timestamp_convention": "SESSION_DATE"}
        return ProviderObservation(self.name, symbol, ticker, ticker, tuple(rows), started, fetched,
                                   provenance_json=canonical(provenance))


@dataclass(frozen=True)
class CaptureResult:
    """Per symbol receipt. Contains reason codes, never provider messages or credentials."""
    run_id: str
    exchange: str
    session_date: str
    symbol: str
    provider: str
    outcome: Outcome
    reason: str
    interval: str = "1d"
    provider_symbol: str | None = None
    instrument_identity: str | None = None
    expected_session_close: str | None = None
    fetch_started_at: str | None = None
    observed_at: str | None = None
    available_at: str | None = None
    event_time: str | None = None
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None
    volume: float | None = None
    provider_raw_timestamp: str | None = None
    verification_status: str | None = None
    verification_basis: str | None = None
    version: str | None = None
    record_hash: str | None = None
    calendar_hash: str | None = None
    data_version: str | None = None
    observations_json: str = "[]"
    warnings: tuple = ()


@dataclass(frozen=True)
class CaptureRunReceipt:
    run_id: str
    exchange: str
    session_date: str | None
    session_close: str | None
    started_at: str
    finished_at: str
    requested_symbols: tuple
    primary_provider: str
    verifying_providers: tuple
    status: str
    systemic_reasons: tuple
    counts: dict
    conflicts: tuple
    calendar_identity: dict
    code_identity: dict
    settlement_delay_minutes: float
    price_tolerance: float
    archive_manifest_id: str | None
    results: tuple
    provider_failures: dict = None
    schema_version: str = CAPTURE_SCHEMA_VERSION

    def to_dict(self):
        return plain(asdict(self))

    @classmethod
    def from_dict(cls, raw):
        raw = {f.name: raw[f.name] for f in fields(cls)}
        for name in ("requested_symbols", "verifying_providers", "systemic_reasons", "conflicts"):
            raw[name] = tuple(raw[name])
        raw["results"] = tuple(CaptureResult(**{**r, "outcome": Outcome(r["outcome"]), "warnings": tuple(r["warnings"])})
                               for r in raw["results"])
        return cls(**raw)


def receipt_path(root, receipt):
    return Path(root) / "capture_runs" / f"{receipt.session_date or 'NO_SESSION'}_{receipt.run_id}.json"


def write_receipt(root, receipt):
    value = receipt.to_dict()
    path = receipt_path(root, receipt)
    if path.exists():
        raise FileExistsError("Capture receipts are immutable")
    atomic_write(path, (canonical({"receipt_hash": digest(value), "receipt": value}) + "\n").encode("utf-8"))
    return path


def load_receipt(path):
    line = json.loads(Path(path).read_text(encoding="utf-8"))
    if digest(line.get("receipt")) != line.get("receipt_hash"):
        raise ArchiveCorruptionError("Capture receipt checksum mismatch")
    return CaptureRunReceipt.from_dict(line["receipt"])


def validate_settlement_delay(delay):
    """Only the policy minimum or a more conservative delay may produce VERIFIED_POINT_IN_TIME bars."""
    if not isinstance(delay, timedelta) or delay < MIN_VERIFIED_SETTLEMENT_DELAY:
        raise ValueError(f"settlement delay must be a timedelta >= {MIN_VERIFIED_SETTLEMENT_DELAY}")
    return delay


def _local(stamp):
    return utc(stamp).astimezone(IST)


def _calendar_identity(exchange, years):
    identity = {}
    for year in sorted(set(years)):
        try:
            calendar = get_calendar(exchange, year)
        except ValueError:
            raise SystemicFailure(CaptureReason.CALENDAR_UNVERIFIED) from None
        if calendar is None:
            raise SystemicFailure(CaptureReason.CALENDAR_UNAVAILABLE)
        identity[str(year)] = {"source": calendar.get("source"), "verified_at": calendar.get("verified_at"),
                               "calendar_hash": digest(calendar)}
    return identity


def _bounds(day, exchange):
    try:
        return session_bounds(day, exchange)
    except ValueError:
        if get_special_session(day, exchange) is not None:
            raise SystemicFailure(CaptureReason.SPECIAL_SESSION_UNSCHEDULED) from None
        raise SystemicFailure(CaptureReason.NON_TRADING_DAY) from None


def resolve_session(exchange, now, requested=None, settlement_delay=SETTLEMENT_DELAY):
    """(session_date, close, next_open, calendar_identity) for the only capturable session at ``now``."""
    validate_settlement_delay(settlement_delay)
    local = _local(now)
    calendars = _calendar_identity(exchange, [local.year])
    for value in calendars.values():
        try:
            verified_at = utc(value["verified_at"])
        except (TypeError, ValueError):
            raise SystemicFailure(CaptureReason.CALENDAR_UNVERIFIED) from None
        if verified_at > utc(now):
            raise SystemicFailure(CaptureReason.CALENDAR_UNVERIFIED)
    try:
        latest = get_expected_trading_date(exchange, local)
    except ValueError as error:
        reason = (CaptureReason.SPECIAL_SESSION_UNSCHEDULED if "SPECIAL SESSION" in str(error)
                  else CaptureReason.CALENDAR_UNAVAILABLE)
        raise SystemicFailure(reason) from None
    session = latest
    if requested is not None:
        session = date.fromisoformat(str(requested))
        try:
            trading = is_trading_day(session, exchange)
        except ValueError:
            raise SystemicFailure(CaptureReason.CALENDAR_UNAVAILABLE) from None
        if not trading:
            raise SystemicFailure(CaptureReason.NON_TRADING_DAY)
        if session > latest:
            raise SystemicFailure(CaptureReason.SESSION_NOT_COMPLETED)
        if session < latest:
            raise SystemicFailure(CaptureReason.NOT_LATEST_SESSION)
    calendars.update(_calendar_identity(exchange, [session.year]))
    _, close = _bounds(session, exchange)
    if utc(now) < utc(close.to_pydatetime() + settlement_delay):
        raise SystemicFailure(CaptureReason.SESSION_NOT_COMPLETED)
    try:
        following = get_next_trading_day(session, exchange)
    except ValueError:
        raise SystemicFailure(CaptureReason.CALENDAR_UNAVAILABLE) from None
    calendars.update(_calendar_identity(exchange, [following.year]))
    next_open, _ = _bounds(following, exchange)
    if utc(now) >= utc(next_open.to_pydatetime()):
        raise SystemicFailure(CaptureReason.CAPTURE_WINDOW_EXPIRED)
    return session, close.to_pydatetime(), next_open.to_pydatetime(), calendars


def _values(row):
    return tuple(row.get(k) for k in VALUE_FIELDS)


def session_row(observation, session):
    """The provider's single row for ``session`` or a rejection reason. Rows are never repaired."""
    if not observation.rows:
        return None, CaptureReason.NO_SESSION_ROW
    matches = []
    for row in observation.rows:
        try:
            stamp = pd.Timestamp(row["raw_timestamp"])
            stamp = stamp.tz_localize(IST) if stamp.tzinfo is None else stamp.tz_convert(IST)
        except (KeyError, TypeError, ValueError):
            return None, CaptureReason.AMBIGUOUS_TIMESTAMP
        if pd.isna(stamp) or stamp != stamp.normalize():
            return None, CaptureReason.AMBIGUOUS_TIMESTAMP
        if stamp.date() > session:
            return None, CaptureReason.FUTURE_ROW
        if stamp.date() == session:
            matches.append(row)
    if not matches:
        return None, CaptureReason.STALE_RESPONSE
    if len({_values(r) for r in matches}) > 1:
        return None, CaptureReason.AMBIGUOUS_ROWS
    row = matches[-1]
    if any(row.get(k) is None for k in PRICE_FIELDS):
        return None, CaptureReason.INCOMPLETE_OHLC
    return row, None


def prices_agree(a, b, tolerance=PRICE_TOLERANCE):
    return all(abs(a[k] - b[k]) <= tolerance + 1e-9 for k in PRICE_FIELDS)


def _summary(observation, row=None, reason=None):
    summary = {"provider": observation.provider if observation else None, "reason": reason}
    if observation is not None:
        summary.update(provider_symbol=observation.provider_symbol, fetch_started_at=observation.fetch_started_at,
                       fetched_at=observation.fetched_at, data_version=observation.data_version)
    if row is not None:
        summary.update(raw_timestamp=row["raw_timestamp"], **{k: row.get(k) for k in VALUE_FIELDS})
    return summary


class DailyBarCapture:
    """Capture orchestration: session correctness, freshness, corroboration and archive ingestion."""

    def __init__(self, store, providers, *, exchange="NSE", clock=None, settlement_delay=SETTLEMENT_DELAY,
                 require_corroboration=False, price_tolerance=PRICE_TOLERANCE, receipt_root=None):
        providers = tuple(providers)
        if not providers:
            raise ValueError("At least one provider is required")
        if len({p.name for p in providers}) != len(providers):
            raise ValueError("Provider names must be unique")
        self.store, self.market = store, MarketArchive(store)
        self.primary, self.verifiers = providers[0], providers[1:]
        self.exchange = exchange.strip().upper()
        self.clock = clock or (lambda: utc_now())
        self.settlement_delay = validate_settlement_delay(settlement_delay)
        self.require_corroboration = require_corroboration
        self.price_tolerance = price_tolerance
        self.receipt_root = Path(receipt_root) if receipt_root is not None else store.root

    def now(self):
        return utc(self.clock())

    def run(self, symbols, *, session_date=None, revision=1):
        if type(revision) is not int or revision < 1:
            raise ValueError("revision must be a positive integer")
        started = self.now()
        requested = tuple(sorted({str(s).strip().upper() for s in symbols}))
        names = (self.primary.name, *[v.name for v in self.verifiers])
        run_id = "cap-" + digest([self.exchange, started, requested, names, session_date, revision])[:16]
        session = close = None
        calendars, systemic, results, manifest_id, failed = {}, [], [], None, {}
        try:
            session, close, next_open, calendars = resolve_session(self.exchange, started, session_date,
                                                                   self.settlement_delay)
            for symbol in requested:
                if SYMBOL_PATTERN.fullmatch(symbol):
                    self.store.read(RecordType.BAR, symbol)
        except SystemicFailure as error:
            systemic.append(error.reason)
        except ArchiveCorruptionError:
            systemic.append(CaptureReason.ARCHIVE_CORRUPT)
        if not systemic:
            for adapter in (self.primary, *self.verifiers):
                try:
                    adapter.preflight()
                except CaptureUnavailable as error:
                    failed[adapter.name] = error.reason
            if self.primary.name in failed:
                systemic.append(failed[self.primary.name])
        if systemic:
            outcome = Outcome.UNAVAILABLE if systemic[0].startswith("PROVIDER") else Outcome.REJECTED
            results = [CaptureResult(run_id, self.exchange, session.isoformat() if session else "", s,
                                     self.primary.name, outcome, systemic[0]) for s in requested]
        else:
            context = dict(run_id=run_id, session=session, close=close, next_open=next_open,
                           calendar_hash=calendars[str(session.year)]["calendar_hash"], revision=revision)
            pending = []
            for symbol in requested:
                try:
                    result, record = self._capture(symbol, context, failed)
                except Exception as error:
                    result, record = self._result(context, symbol, Outcome.REJECTED,
                                                  f"{CaptureReason.INTERNAL_ERROR}:{type(error).__name__}"), None
                results.append(result)
                if record is not None:
                    pending.append(record)
            results, manifest_id = self._ingest(results, pending)
            primary_down = [r for r in results if r.reason in {CaptureReason.PROVIDER_UNAVAILABLE,
                                                                CaptureReason.PROVIDER_AUTH_UNAVAILABLE}]
            if len(requested) > 1 and len(primary_down) == len(requested):
                systemic.append(CaptureReason.PROVIDER_WIDE_FAILURE)
        counts = {o.value: sum(r.outcome == o for r in results) for o in Outcome}
        status = "BLOCKED" if systemic and not counts[Outcome.ARCHIVED.value] else (
            "COMPLETED" if all(r.outcome in {Outcome.ARCHIVED, Outcome.DUPLICATE} for r in results) else "PARTIAL")
        receipt = CaptureRunReceipt(run_id, self.exchange, session.isoformat() if session else None,
            close.isoformat() if close else None, started.isoformat(), self.now().isoformat(), requested,
            self.primary.name, tuple(v.name for v in self.verifiers), status, tuple(systemic), counts,
            tuple(r.symbol for r in results if r.outcome == Outcome.CONFLICT), calendars, code_version(),
            self.settlement_delay.total_seconds() / 60, self.price_tolerance, manifest_id, tuple(results),
            dict(sorted(failed.items())))
        write_receipt(self.receipt_root, receipt)
        return receipt

    def _result(self, context, symbol, outcome, reason, **values):
        return CaptureResult(context["run_id"], self.exchange, context["session"].isoformat(), symbol,
                             self.primary.name, outcome, reason, expected_session_close=context["close"].isoformat(),
                             calendar_hash=context["calendar_hash"], **values)

    def _fetch(self, adapter, symbol, context, failed):
        if adapter.name in failed:
            return None, failed[adapter.name]
        try:
            return adapter.fetch(symbol, self.exchange, context["session"], self.clock), None
        except CaptureUnavailable as error:
            if error.systemic:
                failed[adapter.name] = error.reason
            return None, error.reason
        except Exception:
            return None, CaptureReason.PROVIDER_UNAVAILABLE

    def _capture(self, symbol, context, failed):
        if not SYMBOL_PATTERN.fullmatch(symbol):
            return self._result(context, symbol, Outcome.REJECTED, CaptureReason.INVALID_SYMBOL), None
        session = context["session"]
        observation, reason = self._fetch(self.primary, symbol, context, failed)
        if observation is None:
            # No fallback: a failed trusted provider never yields neutral or substitute data.
            return self._result(context, symbol, Outcome.UNAVAILABLE, reason), None
        row, reason = session_row(observation, session)
        summaries = [_summary(observation, row, reason)]
        base = dict(provider_symbol=observation.provider_symbol, instrument_identity=observation.instrument_identity,
                    fetch_started_at=observation.fetch_started_at.isoformat(), data_version=observation.data_version)
        if row is None:
            outcome = Outcome.UNAVAILABLE if reason == CaptureReason.NO_SESSION_ROW else Outcome.REJECTED
            return self._result(context, symbol, outcome, reason, **base, observations_json=canonical(summaries)), None
        started, fetched = utc(observation.fetch_started_at), utc(observation.fetched_at)
        if not (utc(context["close"] + self.settlement_delay) <= started <= fetched < utc(context["next_open"])):
            return self._result(context, symbol, Outcome.REJECTED, CaptureReason.CLOCK_INVALID, **base,
                                observations_json=canonical(summaries)), None
        candidate = {k: row[k] for k in VALUE_FIELDS}
        warnings, agreeing, disagreeing = [], [], []
        for verifier in self.verifiers:
            other, other_reason = self._fetch(verifier, symbol, context, failed)
            other_row = None
            if other is not None:
                other_row, other_reason = session_row(other, session)
            summaries.append(_summary(other, other_row, other_reason) if other else
                             {"provider": verifier.name, "reason": other_reason})
            if other_row is None:
                warnings.append(f"{CaptureReason.CORROBORATION_UNAVAILABLE}:{verifier.name}")
            elif prices_agree(candidate, other_row, self.price_tolerance):
                agreeing.append(verifier.name)
                if candidate["volume"] != other_row.get("volume"):
                    warnings.append(f"VOLUME_DIFFERS:{verifier.name}")
            else:
                disagreeing.append(verifier.name)
        observed = fetched
        values = dict(base, provider_raw_timestamp=row["raw_timestamp"], observations_json=canonical(summaries),
                      event_time=pd.Timestamp(session).isoformat(), **candidate)
        if disagreeing:
            return self._result(context, symbol, Outcome.CONFLICT, CaptureReason.PROVIDER_DISAGREEMENT, **values), None
        if self.require_corroboration and not agreeing:
            return self._result(context, symbol, Outcome.UNAVAILABLE, CaptureReason.CORROBORATION_UNAVAILABLE,
                                **values), None
        available = self.now()
        if not observed <= available < utc(context["next_open"]):
            return self._result(context, symbol, Outcome.REJECTED, CaptureReason.CLOCK_INVALID, **values), None
        version = f"capture:{self.primary.name}:{session.isoformat()}:r{context['revision']}"
        provenance = {"verification_basis": VERIFICATION_BASIS, "capture_run_id": context["run_id"],
            "capture_schema_version": CAPTURE_SCHEMA_VERSION, "expected_session_close": context["close"],
            "capture_window_closes_at": context["next_open"], "fetch_started_at": started,
            "provider_raw_timestamp": row["raw_timestamp"], "provider_symbol": observation.provider_symbol,
            "instrument_identity": observation.instrument_identity, "data_version": observation.data_version,
            "provider_provenance": json.loads(observation.provenance_json), "corroborated_by": agreeing,
            "calendar_hash": context["calendar_hash"], "settlement_delay_minutes": self.settlement_delay.total_seconds() / 60}
        record = HistoricalBarVersion(symbol, self.exchange, self.primary.name, "1d", values["event_time"],
            *(candidate[k] for k in VALUE_FIELDS), version, VerificationStatus.VERIFIED_POINT_IN_TIME,
            observed_at=observed, available_at=available, price_basis=f"{self.primary.name}_DAILY_AS_PUBLISHED",
            source_record_id=f"{observation.provider_symbol}:{session.isoformat()}", provenance_json=provenance,
            warnings=tuple(sorted(warnings)))
        values.update(observed_at=observed.isoformat(), available_at=available.isoformat(), version=version,
                      verification_basis=VERIFICATION_BASIS, warnings=record.warnings)
        if impossible_ohlc(record):
            return self._result(context, symbol, Outcome.REJECTED, CaptureReason.IMPOSSIBLE_OHLC, **values), None
        stored = [r for r in self.market.versions(symbol, source=self.primary.name)
                  if r.event_time == record.event_time]
        same = [r for r in stored if r.identity() == record.identity()]
        if same:
            if same[0].values() == record.values():
                return self._result(context, symbol, Outcome.DUPLICATE, CaptureReason.DUPLICATE,
                                    record_hash=same[0].content_hash, **values), None
            return self._result(context, symbol, Outcome.CONFLICT, CaptureReason.VERSION_CONFLICT, **values), None
        latest = max(stored, key=lambda r: r.available_at, default=None)
        if latest is not None and latest.values() == record.values():
            return self._result(context, symbol, Outcome.DUPLICATE, CaptureReason.DUPLICATE,
                                record_hash=latest.content_hash, **values), None
        return self._result(context, symbol, Outcome.ARCHIVED, CaptureReason.ARCHIVED,
                            verification_status=VerificationStatus.VERIFIED_POINT_IN_TIME.value,
                            record_hash=record.content_hash, **values), record

    def _ingest(self, results, records):
        if not records:
            return results, None
        ingestion = self.market.ingest(records, source=self.primary.name, now=self.now())
        accepted = {r.content_hash for r in ingestion.accepted} | {r.content_hash for r in ingestion.duplicates}
        rejected = {}
        for reason, payload in ingestion.rejected:
            rejected[payload.get("symbol")] = reason
        final = []
        for result in results:
            if result.outcome == Outcome.ARCHIVED and result.record_hash not in accepted:
                values = {**asdict(result), "outcome": Outcome.REJECTED, "verification_status": None,
                          "reason": f"{CaptureReason.ARCHIVE_REJECTED}:{rejected.get(result.symbol, 'UNKNOWN')}"}
                result = CaptureResult(**values)
            final.append(result)
        return final, ingestion.manifest.archive_id
