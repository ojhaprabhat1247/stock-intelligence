from dataclasses import dataclass, field
from datetime import datetime, timezone
from math import isfinite
from typing import Any, Mapping


UNIVERSE_POLICY_VERSION = "nse-universe-v1.0"


def utc_time(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Universe evaluation time must be timezone-aware")
    return value.astimezone(timezone.utc)


@dataclass(frozen=True)
class UniverseInstrument:
    symbol: str
    exchange: str
    trading_symbol: str
    instrument_type: str | None
    series: str | None
    provider: str
    observed_at: datetime
    available_at: datetime
    token: str | None = None
    lot_size: int | None = None
    tick_size: float | None = None
    active: bool | None = None
    sector: str | None = None
    industry: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class UniverseSnapshot:
    instruments: tuple[UniverseInstrument, ...]
    source: str
    version: str
    observed_at: datetime | None
    available_at: datetime | None
    status: str = "AVAILABLE"
    point_in_time_status: str = "CURRENT_ONLY_NOT_SURVIVORSHIP_FREE"
    input_count: int = 0
    rejected_reasons: Mapping[str, int] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ScanControls:
    # Conservative operational defaults, not provider-published rate limits.
    max_symbols: int = 50
    include_symbols: tuple[str, ...] = ()
    exclude_symbols: tuple[str, ...] = ()
    batch_size: int = 10
    batch_pause_seconds: float = 1.0
    symbol_pause_seconds: float = 0.25
    request_pause_seconds: float = 0.5
    min_usable_history: int = 6  # Same minimum core history as Technical V2.
    exclude_etfs: bool = True

    def __post_init__(self):
        for name in ("max_symbols", "batch_size", "min_usable_history"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if self.max_symbols > 500:
            raise ValueError("V1 bounds each scan to at most 500 symbols")
        if self.min_usable_history < 6:
            raise ValueError("At least six completed core price bars are required")
        for name in ("batch_pause_seconds", "symbol_pause_seconds", "request_pause_seconds"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isfinite(value) or value < 0:
                raise ValueError(f"{name} must be finite and nonnegative")
        if not isinstance(self.exclude_etfs, bool):
            raise ValueError("exclude_etfs must be boolean")
        for name in ("include_symbols", "exclude_symbols"):
            values = getattr(self, name)
            if isinstance(values, str) or any(not isinstance(v, str) or not v.strip() for v in values):
                raise ValueError(f"{name} must contain nonempty symbols")
            object.__setattr__(self, name, tuple(sorted({v.strip().upper() for v in values})))
