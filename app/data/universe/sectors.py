"""Explicit sector mapping. No classification by company name or symbol."""
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from hashlib import sha256
import json
from math import isfinite
from typing import Protocol

from .models import utc_time


@dataclass(frozen=True)
class SectorClassification:
    symbol: str
    sector_id: str = "UNKNOWN"
    sector_name: str = "UNKNOWN"
    source: str = "UNAVAILABLE"
    confidence: float = 0.0
    observed_at: datetime | None = None
    available_at: datetime | None = None
    benchmark: str | None = None
    industry: str | None = None
    version: str = "UNAVAILABLE"
    point_in_time_status: str = "CURRENT_ONLY_UNVERIFIED_HISTORY"
    conflicts: tuple = ()
    provider_errors: tuple[str, ...] = ()

    def as_dict(self):
        result = asdict(self)
        for name in ("observed_at", "available_at"):
            result[name] = result[name].isoformat() if result[name] else None
        return result


class SectorClassificationProvider(Protocol):
    version: str

    def classify(self, symbol: str, *, evaluation_time: datetime,
                 mode: str = "LIVE") -> SectorClassification: ...


class ConfiguredSectorProvider:
    """Use the project's existing mappings as current configuration evidence.

    Confidence denotes an explicit mapping, not statistical accuracy. The
    config has no historical versions and cannot certify replay classification.
    """
    def __init__(self):
        from app.data.symbol_universe import STOCK_UNIVERSE, SECTOR_BENCHMARKS
        from app.data.providers.angel_one import _ANGEL_INDEX_MAPPINGS
        self._mappings = {}
        for symbol, config in STOCK_UNIVERSE.items():
            sector = config["sector"]
            benchmark = SECTOR_BENCHMARKS.get(sector)
            self._mappings[symbol] = SectorClassification(
                symbol, sector, sector, "PROJECT_SECTOR_CONFIG", 100.0,
                benchmark=benchmark if benchmark in _ANGEL_INDEX_MAPPINGS else None)
        self.version = classification_version(self._mappings.values())

    def classify(self, symbol, *, evaluation_time, mode="LIVE"):
        now = utc_time(evaluation_time)
        symbol = symbol.strip().upper()
        _check_mode(mode)
        value = self._mappings.get(symbol)
        if mode == "HISTORICAL_REPLAY" or value is None:
            return _unknown(symbol, self.version, mode)
        # As in V1, these mark observation of current configuration at evaluation,
        # not a historical publication date or effective classification date.
        return replace(value, observed_at=now, available_at=now, version=self.version)


def _hash(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def classification_version(classifications):
    """Hash material classification content; exclude retrieval clocks and ordering."""
    fields = ("symbol", "sector_id", "sector_name", "industry", "source", "confidence", "benchmark")
    content = [{name: getattr(item, name) for name in fields} for item in classifications]
    return _hash(["sector-classification-v1", sorted(content, key=lambda row: row["symbol"])])


def _check_mode(mode):
    if mode not in {"LIVE", "HISTORICAL_REPLAY"}:
        raise ValueError("Unsupported sector classification mode")


def _unknown(symbol, version, mode="LIVE"):
    return SectorClassification(symbol, version=version, point_in_time_status=(
        "HISTORICAL_CLASSIFICATION_UNAVAILABLE" if mode == "HISTORICAL_REPLAY"
        else "CURRENT_ONLY_UNVERIFIED_HISTORY"))


def validate_classification(value, symbol, evaluation_time):
    """Validate injected provider evidence at the boundary before use."""
    if (not isinstance(value, SectorClassification) or value.symbol != symbol
            or any(not isinstance(getattr(value, name), str) or not getattr(value, name).strip()
                   for name in ("sector_id", "sector_name", "source", "version"))
            or any(getattr(value, name) is not None and not isinstance(getattr(value, name), str)
                   for name in ("benchmark", "industry"))
            or isinstance(value.confidence, bool) or not isinstance(value.confidence, (int, float))
            or not isfinite(value.confidence) or not 0 <= value.confidence <= 100):
        raise ValueError("Invalid sector classification contract")
    if value.sector_id != "UNKNOWN":
        if value.source == "UNAVAILABLE":
            raise ValueError("Mapped classification requires provenance")
        if not utc_time(value.observed_at) <= utc_time(value.available_at) <= utc_time(evaluation_time):
            raise ValueError("Sector classification not available as of scan")
    elif value.confidence != 0 or value.benchmark is not None:
        raise ValueError("UNKNOWN cannot supply a sector benchmark or confidence")
    return value


class ReferenceSectorProvider:
    """Explicit, provenance-bearing reference records supplied by the caller.

    This boundary cannot certify a source's truth. No new reference dataset is
    bundled: load only independently verified data, never ticker/name guesses.
    Retrieval timestamps alone do not authorize historical replay.
    """
    def __init__(self, classifications):
        self._mappings = {}
        for value in classifications:
            validate_classification(value, value.symbol, value.available_at)
            if value.symbol != value.symbol.strip().upper() or not value.symbol:
                raise ValueError("Reference symbols must be normalized")
            if value.symbol in self._mappings:
                raise ValueError("Duplicate reference classification; resolve explicitly")
            self._mappings[value.symbol] = value
        self.version = classification_version(self._mappings.values())

    def classify(self, symbol, *, evaluation_time, mode="LIVE"):
        now = utc_time(evaluation_time)
        _check_mode(mode)
        symbol = symbol.strip().upper()
        value = self._mappings.get(symbol)
        if mode == "HISTORICAL_REPLAY" or value is None:
            return _unknown(symbol, self.version, mode)
        validate_classification(value, symbol, now)
        return replace(value, version=self.version, point_in_time_status="CURRENT_ONLY_UNVERIFIED_HISTORY")


class CompositeSectorProvider:
    """First available provider wins; retain contradictory sector/industry audit.

    Provider order is explicit precedence, included in the version. UNKNOWN is
    absence, never a contrary vote. Conflicts never combine classifications or
    fill a winner's missing industry with a losing provider's industry.
    """
    def __init__(self, providers):
        self.providers = tuple(providers)
        self.version = _hash(["sector-precedence-v1", [p.version for p in self.providers]])

    def classify(self, symbol, *, evaluation_time, mode="LIVE"):
        now = utc_time(evaluation_time)
        _check_mode(mode)
        symbol = symbol.strip().upper()
        if mode == "HISTORICAL_REPLAY":
            return _unknown(symbol, self.version, mode)
        candidates, errors = [], []
        for index, provider in enumerate(self.providers):
            try:
                value = validate_classification(provider.classify(symbol, evaluation_time=now, mode=mode), symbol, now)
                errors.extend(value.provider_errors)
                if value.sector_id != "UNKNOWN":
                    candidates.append((index, value))
            except Exception as error:
                errors.append(f"PROVIDER_{index}:{type(error).__name__}")
        if not candidates:
            return replace(_unknown(symbol, self.version), provider_errors=tuple(errors))
        winner_index, winner = candidates[0]
        conflicts = [conflict for _, value in candidates for conflict in value.conflicts]
        for index, value in candidates[1:]:
            if (value.sector_id != winner.sector_id or
                    (winner.industry is not None and value.industry is not None and winner.industry != value.industry)):
                conflicts.append({"symbol": symbol, "winner_source": winner.source,
                    "winner_provider_index": winner_index, "winner_sector_id": winner.sector_id,
                    "winner_industry": winner.industry, "other_source": value.source,
                    "other_provider_index": index, "other_sector_id": value.sector_id,
                    "other_industry": value.industry})
        return replace(winner, version=self.version, conflicts=tuple(conflicts), provider_errors=tuple(errors))


def classify_symbols(symbols, provider, *, evaluation_time, mode="LIVE"):
    """Isolate bad symbols and block current-only providers in historical mode."""
    from app.data.providers.angel_one import _ANGEL_INDEX_MAPPINGS
    _check_mode(mode)
    utc_time(evaluation_time)
    values, errors = {}, {}
    version = getattr(provider, "version", "UNVERSIONED_PROVIDER")
    for symbol in sorted(set(symbols)):
        try:
            value = (_unknown(symbol, version, mode) if mode == "HISTORICAL_REPLAY" else
                     validate_classification(provider.classify(symbol, evaluation_time=evaluation_time, mode=mode),
                                             symbol, evaluation_time))
            if value.benchmark not in _ANGEL_INDEX_MAPPINGS:
                value = replace(value, benchmark=None)
        except Exception as error:
            errors[symbol] = type(error).__name__
            value = _unknown(symbol, version, mode)
        values[symbol] = value
    return values, errors


def sector_coverage(classifications, *, version, conflict_limit=20):
    """Compact aggregate; sample conflicts rather than serializing the dataset."""
    values = tuple(classifications)
    mapped = [value for value in values if value.sector_id != "UNKNOWN"]
    conflicts = [conflict for value in values for conflict in value.conflicts]
    return {"mapped_count": len(mapped), "unknown_count": len(values) - len(mapped),
        "total_count": len(values), "coverage_percent": len(mapped) / len(values) * 100 if values else 0.0,
        "source_breakdown": dict(sorted(Counter(value.source for value in mapped).items())),
        "classification_version": version, "conflict_count": len(conflicts),
        "conflicts": conflicts[:conflict_limit], "conflicts_truncated": len(conflicts) > conflict_limit,
        "provider_error_count": sum(len(value.provider_errors) for value in values)}
