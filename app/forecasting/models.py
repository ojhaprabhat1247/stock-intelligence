"""Research forecasts, deliberately independent of execution authority."""
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from math import isfinite
from typing import Mapping


class ForecastHorizon(str, Enum):
    SHORT_TERM = "SHORT_TERM"
    MEDIUM_TERM = "MEDIUM_TERM"
    LONG_TERM = "LONG_TERM"


class ForecastCalibrationStatus(str, Enum):
    HEURISTIC_PRIOR = "HEURISTIC_PRIOR"
    PARTIALLY_CALIBRATED = "PARTIALLY_CALIBRATED"
    CALIBRATED = "CALIBRATED"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True)
class ForecastEvidence:
    channel: str
    score: float | None = None
    confidence: float = 0.
    coverage: float = 0.
    source_quality: float = 0.
    observed_at: datetime | None = None
    available_at: datetime | None = None
    source: str | None = None
    historical_supported: bool = False
    horizon: ForecastHorizon | None = None
    fact_ids: tuple[str, ...] = ()
    state: str = "UNAVAILABLE"
    reason: str | None = None


@dataclass(frozen=True)
class ForecastVolatility:
    daily_log_volatility: float
    sample_count: int
    observed_at: datetime
    available_at: datetime
    source: str
    historical_supported: bool = False
    method: str = "SAMPLE_STD_DAILY_LOG_RETURNS"


@dataclass(frozen=True)
class ForecastRegime:
    state: str
    observed_at: datetime
    available_at: datetime
    source: str
    historical_supported: bool = False


@dataclass(frozen=True)
class ForecastInputs:
    symbol: str
    evaluation_time: datetime
    evidence: tuple[ForecastEvidence, ...] = ()
    mode: str = "LIVE"
    volatility: ForecastVolatility | None = None
    regime: ForecastRegime | None = None
    risk_context: Mapping = field(default_factory=dict)
    source_versions: Mapping = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    reference: Mapping = field(default_factory=dict)

    def __post_init__(self):
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise ValueError("Symbol required")
        if (not isinstance(self.evaluation_time, datetime) or self.evaluation_time.tzinfo is None
                or self.evaluation_time.utcoffset() is None):
            raise ValueError("Timezone-aware evaluation_time required")
        if self.mode not in {"LIVE", "HISTORICAL_REPLAY"}:
            raise ValueError("Unsupported evaluation mode")
        seen = set()
        from .policy import MAX_AGE_DAYS
        for item in self.evidence:
            if not isinstance(item, ForecastEvidence):
                raise ValueError("ForecastEvidence required")
            if item.channel not in MAX_AGE_DAYS or (item.horizon is not None and not isinstance(item.horizon, ForecastHorizon)):
                raise ValueError("Unknown evidence channel/horizon")
            if not isinstance(item.fact_ids, tuple) or any(not isinstance(f, str) or not f for f in item.fact_ids):
                raise ValueError("Fact IDs must be nonempty strings")
            key = (item.channel, item.horizon)
            if key in seen:
                raise ValueError("Duplicate forecast channel/horizon")
            seen.add(key)
        object.__setattr__(self, "symbol", self.symbol.strip().upper())
        object.__setattr__(self, "evidence", tuple(sorted(self.evidence,
            key=lambda e: (e.channel, e.horizon.value if e.horizon else ""))))


@dataclass(frozen=True)
class ForecastDistribution:
    upside_probability: float
    neutral_probability: float
    downside_probability: float

    def __post_init__(self):
        values = (self.upside_probability, self.neutral_probability, self.downside_probability)
        if not all(isfinite(v) and 0 <= v <= 1 for v in values) or abs(sum(values) - 1) > 1e-10:
            raise ValueError("Invalid three-way distribution")


@dataclass(frozen=True)
class ForecastScenario:
    name: str
    heuristic_weight: float | None
    expected_direction: str
    return_range_pct: tuple[float, float] | None
    thesis: str
    invalidation: tuple[str, ...]


@dataclass(frozen=True)
class ForecastResult:
    horizon: ForecastHorizon
    state: str = "UNAVAILABLE"
    directional_score: float | None = None
    probability_estimate: ForecastDistribution | None = None
    confidence: float = 0.
    coverage: float = 0.
    calibration_status: ForecastCalibrationStatus = ForecastCalibrationStatus.UNAVAILABLE
    scenarios: tuple[ForecastScenario, ...] = ()
    expected_range: Mapping = field(default_factory=dict)
    invalidation: tuple[str, ...] = ()
    drivers: tuple[Mapping, ...] = ()
    conflicts: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    evidence_audit: Mapping = field(default_factory=dict)
    confidence_components: Mapping = field(default_factory=dict)
