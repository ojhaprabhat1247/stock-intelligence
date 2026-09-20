"""Explicit sector mapping. No classification by company name or symbol."""
from dataclasses import asdict, dataclass
from datetime import datetime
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

    def as_dict(self):
        result = asdict(self)
        for name in ("observed_at", "available_at"):
            result[name] = result[name].isoformat() if result[name] else None
        return result


class SectorClassificationProvider(Protocol):
    def classify(self, symbol: str, *, evaluation_time: datetime,
                 mode: str = "LIVE") -> SectorClassification: ...


class ConfiguredSectorProvider:
    """Use the project's existing mappings as current configuration evidence.

    Confidence denotes an explicit mapping, not statistical accuracy. The
    config has no historical versions and cannot certify replay classification.
    """
    def classify(self, symbol, *, evaluation_time, mode="LIVE"):
        from app.data.symbol_universe import STOCK_UNIVERSE, SECTOR_BENCHMARKS
        from app.data.providers.angel_one import _ANGEL_INDEX_MAPPINGS
        now = utc_time(evaluation_time)
        symbol = symbol.strip().upper()
        if mode not in {"LIVE", "HISTORICAL_REPLAY"}:
            raise ValueError("Unsupported sector classification mode")
        config = STOCK_UNIVERSE.get(symbol)
        if mode == "HISTORICAL_REPLAY" or not config:
            return SectorClassification(symbol)
        sector = config["sector"]
        benchmark = SECTOR_BENCHMARKS.get(sector)
        # Restrict V1 to benchmarks with a concrete existing spot-index resolver.
        if benchmark not in _ANGEL_INDEX_MAPPINGS:
            benchmark = None
        return SectorClassification(symbol, sector, sector, "PROJECT_SECTOR_CONFIG",
                                    100.0, now, now, benchmark)
