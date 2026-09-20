from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class RotationPolicy:
    version: str = "sector-rotation-research-v1.0"
    # Percentage-point RS and fixed 21-session RS change over five sessions.
    # Research thresholds, not calibrated forecasts or probabilities.
    neutral_band: float = 0.5
    change_band: float = 0.1

    def __post_init__(self):
        from math import isfinite
        if not all(isfinite(v) and v >= 0 for v in (self.neutral_band, self.change_band)):
            raise ValueError("Rotation bands must be finite and nonnegative")


@dataclass(frozen=True)
class RotationResult:
    sector_id: str
    state: str
    as_of: str
    available_at: str | None = None
    periods: dict[str, dict[str, Any]] = field(default_factory=dict)
    relative_strength_score: float | None = None
    acceleration: str = "UNAVAILABLE"
    rs_trend: float | None = None
    trend_direction: str = "UNAVAILABLE"
    coverage: float = 0.0
    confidence: float = 0.0
    data_quality: str = "UNAVAILABLE"
    reason: str | None = None
    policy_version: str = "sector-rotation-research-v1.0"
    availability_basis: str = "UNAVAILABLE"
    breadth_status: str = "UNAVAILABLE_NO_VERIFIED_CONSTITUENTS"
    execution_authority: bool = False
    benchmark_metadata: dict[str, Any] = field(default_factory=dict)
