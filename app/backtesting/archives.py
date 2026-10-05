"""Offline immutable archives and the sole feature preparation boundary.

Acquisition happens outside replay. Never infer historical availability from a
download time, filing period end, or a current provider's latest values.
"""
from dataclasses import asdict, dataclass, replace
import json
import pandas as pd

from app.fundamentals.models import FundamentalHistory, FinancialPeriod, CompanyFinancialType
from app.technical_v2.bars import BarContract, eligible_bars, timestamp
from app.valuation.inputs import eligible_history
from app.valuation.policy import POLICY as VALUATION_POLICY
from .models import (ReplayContext, ReplayFailure, FailurePhase, UniverseMode,
                     canonical, digest, utc)

BAR_FIELDS = ("Open", "High", "Low", "Close", "Volume", "observed_at", "available_at")
FINANCIAL_METADATA = ("period_start", "period_end", "available_at", "observed_at", "availability_basis",
    "reporting_basis", "source_url", "currency", "historical_version_available", "revision_id",
    "eps_verified", "eps_kind", "eps_scope", "eps_comparable_basis")


class ArchiveError(ValueError):
    pass


def frame_json(frame):
    rows = []
    for index, row in frame.iterrows():
        item = {"at": index.isoformat()}
        for key in BAR_FIELDS:
            if key in frame:
                value = row[key]
                if pd.isna(value):
                    value = None
                elif hasattr(value, "item"):
                    value = value.item()
                item[key] = value
        rows.append(item)
    # Equal-version conflicts are retained for eligible_bars to reject.
    return canonical(sorted(rows, key=lambda r: (r["at"], canonical(r))))


def read_frame(payload):
    rows = json.loads(payload)
    if not rows:
        return pd.DataFrame(columns=BAR_FIELDS, index=pd.DatetimeIndex([]))
    data = pd.DataFrame(rows)
    data.index = pd.DatetimeIndex(pd.to_datetime(data.pop("at")))
    return data


@dataclass(frozen=True)
class BarArchive:
    symbol: str
    source: str
    version: str
    rows_json: str
    revision_status: str = "UNVERIFIED_CURRENT_VINTAGE"
    price_basis: str = "UNVERIFIED"
    comparable_prices_verified: bool = False

    @classmethod
    def from_frame(cls, symbol, frame, *, source, version, **kwargs):
        if not source or not version or not isinstance(frame.index, pd.DatetimeIndex):
            raise ValueError("Timestamped bars and source/version required")
        return cls(symbol.strip().upper(), source, version, frame_json(frame), **kwargs)

    @property
    def content_hash(self):
        return digest(asdict(self))

    def as_of(self, contract):
        if self.revision_status != "VERIFIED_ARCHIVED_VERSIONS":
            raise ArchiveError("HISTORICAL_BAR_VERSIONS_UNVERIFIED")
        rows = []
        cutoff = utc(contract.evaluation_time)
        for row in json.loads(self.rows_json):
            if timestamp(row["at"]).date() > timestamp(cutoff).date():
                continue
            try:
                available = utc(row.get("available_at"))
                if available > cutoff:
                    continue
                observed = utc(row.get("observed_at"))
            except (ValueError, TypeError):
                raise ArchiveError("VERSIONED_OBSERVATIONS_REQUIRED") from None
            if observed <= cutoff:
                rows.append(row)
        if not rows:
            raise ArchiveError("NO_BARS_AVAILABLE_AS_OF")
        return eligible_bars(read_frame(canonical(rows)), replace(contract, provider=self.source))


class FeatureArchive:
    """An in-memory cache of immutable archives, shared across dates/benchmarks.

    There is deliberately no provider callback or latest FundamentalService.
    Use explicit acquisition once, then persist these archives with RunStorage.
    """
    def __init__(self, bars, *, fundamentals=(), sectors=()):
        self._bars = {}
        for item in bars:
            if not isinstance(item, BarArchive) or item.symbol in self._bars:
                raise ValueError("Unique BarArchive per symbol required")
            self._bars[item.symbol] = item
        self._fundamentals = {}
        for history in fundamentals:
            if not isinstance(history, FundamentalHistory):
                raise ValueError("Historical periods required; latest analyses are forbidden")
            if history.symbol in self._fundamentals:
                raise ValueError("Duplicate fundamental history")
            raw = asdict(history)
            for field in ("annual", "quarterly"):
                for p in raw[field]:
                    p["metadata"] = {k: p["metadata"][k] for k in FINANCIAL_METADATA if k in p["metadata"]}
            self._fundamentals[history.symbol] = canonical(raw)
        self._sectors = tuple(canonical(s) for s in sectors)

    def bars(self, symbol):
        if symbol not in self._bars:
            raise ArchiveError("BAR_ARCHIVE_UNAVAILABLE")
        return self._bars[symbol]

    def identity(self):
        return {"bars": {s: {"source": b.source, "version": b.version,
                "content_hash": b.content_hash, "revision_status": b.revision_status,
                "price_basis": b.price_basis} for s, b in sorted(self._bars.items())},
            "fundamentals": {s: digest(p) for s, p in sorted(self._fundamentals.items())},
            "sectors": sorted(digest(p) for p in self._sectors)}

    def historical_fundamentals(self, symbol, now):
        raw = self._fundamentals.get(symbol)
        return select_history(raw, symbol, now) if raw else None

    def historical_sector(self, symbol, now):
        candidates = []
        for payload in self._sectors:
            value = json.loads(payload)
            if value.get("symbol") != symbol or value.get("historical_verified") is not True:
                continue
            if not value.get("source") or not value.get("version") or not value.get("benchmark"):
                continue
            try:
                if (utc(value["observed_at"]) <= utc(value["available_at"]) <= now
                        and utc(value["valid_from"]) <= now < utc(value["valid_until"])):
                    candidates.append(value)
            except (ValueError, TypeError, KeyError):
                continue
        if len(candidates) > 1:
            raise ArchiveError("AMBIGUOUS_HISTORICAL_SECTOR")
        if not candidates:
            return {"symbol": symbol, "sector_id": "UNKNOWN", "source": "UNAVAILABLE",
                "reason": "HISTORICAL_SECTOR_CLASSIFICATION_UNAVAILABLE"}
        keys = ("symbol", "sector_id", "source", "version", "benchmark", "observed_at", "available_at",
                "valid_from", "valid_until", "historical_verified")
        return {k: candidates[0].get(k) for k in keys}


def select_history(payload, symbol, now):
    """Select latest archived revision eligible at T, then rebuild from periods."""
    raw = json.loads(payload)
    selected = {}
    for field in ("annual", "quarterly"):
        revisions = {}
        for period in raw[field]:
            meta = period["metadata"]
            try:
                if (meta.get("historical_version_available") is not True or not meta.get("revision_id")
                        or not utc(meta["observed_at"]) <= utc(meta["available_at"]) <= now):
                    continue
            except (ValueError, TypeError, KeyError):
                continue
            key = period["period"]
            old = revisions.get(key)
            if old and utc(old["metadata"]["available_at"]) == utc(meta["available_at"]) and old != period:
                raise ArchiveError("CONFLICTING_FINANCIAL_REVISION")
            if old is None or utc(meta["available_at"]) > utc(old["metadata"]["available_at"]):
                revisions[key] = period
        selected[field] = tuple(FinancialPeriod(**p) for p in revisions.values())
    try:
        company_time = utc(raw.get("company_type_available_at"))
        company_type = raw["company_type"] if company_time <= now else "UNKNOWN"
    except (ValueError, TypeError):
        company_type, company_time = "UNKNOWN", None
    history = FundamentalHistory(symbol, **selected, source=raw["source"],
        company_type=CompanyFinancialType(company_type), company_type_source=raw.get("company_type_source") if company_type != "UNKNOWN" else None,
        company_type_available_at=company_time if company_type != "UNKNOWN" else None)
    try:
        return eligible_history(history, symbol, now, VALUATION_POLICY)
    except ValueError as error:
        if str(error) == "NO_AS_OF_FINANCIAL_PERIODS":
            return None
        raise ArchiveError("HISTORICAL_FINANCIAL_PERIODS_INVALID") from None


def universe_at(request, now):
    mode = request.universe_mode
    if mode == UniverseMode.VERIFIED_POINT_IN_TIME_UNIVERSE:
        candidates = [m for m in request.membership if m.historical_verified and m.source and m.version
            and utc(m.membership_as_of) <= utc(m.available_at) <= now < utc(m.valid_until)]
        if len(candidates) != 1:
            raise ArchiveError("VERIFIED_MEMBERSHIP_SNAPSHOT_REQUIRED")
        membership = candidates[0]
        symbols = tuple(sorted({s.strip().upper() for s in membership.symbols}))
        if not symbols or (request.symbols and set(request.symbols) != set(symbols)):
            raise ArchiveError("MEMBERSHIP_SYMBOLS_MISMATCH")
        return symbols, {"universe_mode": mode.value, "universe_source": membership.source,
            "membership_as_of": membership.membership_as_of, "version": membership.version,
            "survivorship_status": "VERIFIED_MEMBERSHIP_INCLUDING_DELISTED" if membership.includes_delisted
                else "HISTORICAL_MEMBERSHIP_DELISTING_COVERAGE_UNVERIFIED"}
    return request.symbols, {"universe_mode": mode.value, "universe_source": request.universe_source,
        "membership_as_of": None, "survivorship_status": "NOT_SURVIVORSHIP_FREE"}


def prepare_context(request, symbol, now, archive):
    """No future row, current classification, or latest analysis crosses here."""
    now = utc(now)
    symbols, universe = universe_at(request, now)
    if symbol not in symbols or now not in request.evaluation_times:
        raise ArchiveError("EVENT_NOT_IN_REPLAY_REQUEST")
    contract = BarContract(request.interval, now, request.convention, "STRICT_REPLAY", request.exchange)
    failures, sources, frames = [], {}, {}
    for key, identity in (("stock", symbol), ("market", request.benchmark)):
        try:
            bars = archive.bars(identity)
            frames[key] = frame_json(bars.as_of(contract))
            sources[key] = {"source": bars.source, "version": bars.version,
                "eligible_hash": digest(frames[key]), "revision_status": bars.revision_status,
                "price_basis": bars.price_basis, "comparable_prices_verified": bars.comparable_prices_verified}
        except Exception as error:
            if key == "stock":
                raise
            failures.append(ReplayFailure(symbol, now, FailurePhase.MARKET_DATA,
                "BENCHMARK_" + (str(error) if isinstance(error, ArchiveError) else type(error).__name__), False))
            frames[key] = None
    try:
        classification = archive.historical_sector(symbol, now)
    except ArchiveError:
        classification = {"symbol": symbol, "sector_id": "UNKNOWN", "source": "UNAVAILABLE",
            "reason": "AMBIGUOUS_HISTORICAL_SECTOR"}
    frames["sector"] = None
    if classification.get("sector_id") != "UNKNOWN":
        try:
            bars = archive.bars(classification["benchmark"])
            frames["sector"] = frame_json(bars.as_of(contract))
            sources["sector"] = {"source": bars.source, "version": bars.version,
                "eligible_hash": digest(frames["sector"]), "revision_status": bars.revision_status}
        except Exception:
            failures.append(ReplayFailure(symbol, now, FailurePhase.MARKET_DATA, "SECTOR_BARS_UNAVAILABLE", False))
    try:
        history = archive.historical_fundamentals(symbol, now)
    except Exception as error:
        history = None
        failures.append(ReplayFailure(symbol, now, FailurePhase.FUNDAMENTALS,
            str(error) if isinstance(error, ArchiveError) else type(error).__name__, False))
    sources["fundamentals"] = {"revision_status": "ARCHIVED_ELIGIBLE_VERSIONS_ONLY" if history else "UNAVAILABLE_UNVERIFIED_HISTORY"}
    from app.technical_v2 import bars as bar_rules
    years = sorted({t.year for payload in frames.values() if payload for t in read_frame(payload).index})
    calendars = {}
    for year in years:
        value = bar_rules.get_calendar(request.exchange, year)
        try:
            if value is None or utc(value["verified_at"]) > now or utc(value.get("fetched_at", value["verified_at"])) > now:
                raise ValueError("Unavailable as of replay")
        except (KeyError, ValueError, TypeError):
            raise ArchiveError("CALENDAR_NOT_VERIFIED_AS_OF") from None
        calendars[str(year)] = {"content_hash": digest(value), "snapshot": value}
    sources["calendars"] = calendars
    return ReplayContext(request.run_id, symbol, now, frames["stock"], frames["market"], frames["sector"],
        canonical(history) if history else None, canonical(sources), canonical(asdict(contract)),
        canonical(universe), canonical(classification), request.capital, request.risk_percent, tuple(failures))
