from dataclasses import dataclass, field, asdict
from enum import Enum
from math import isfinite

ENGINE_VERSION = "TECHNICAL_V2.0"
POLICY_VERSION = "SWING_FOUNDATION_1"


class Family(str, Enum):
    TREND_STRUCTURE = "TREND_STRUCTURE"
    MOMENTUM_ACCELERATION = "MOMENTUM_ACCELERATION"
    VOLUME_PARTICIPATION = "VOLUME_PARTICIPATION"
    BREAKOUT_BASE = "BREAKOUT_BASE"
    VOLATILITY_COMPRESSION = "VOLATILITY_COMPRESSION"
    RELATIVE_STRENGTH_LEADERSHIP = "RELATIVE_STRENGTH_LEADERSHIP"
    MARKET_SECTOR_CONTEXT = "MARKET_SECTOR_CONTEXT"
    EXECUTION_RISK = "EXECUTION_RISK"


@dataclass(frozen=True)
class Evidence:
    family: Family
    state: str
    score: float | None
    quality: float
    confidence: float
    coverage: float
    interval: str
    as_of: str
    available_at: str
    source_window: tuple[str, str]
    reasons: tuple[str, ...] = ()
    metrics: dict = field(default_factory=dict)
    owner_facts: tuple[str, ...] = ()
    references: tuple[str, ...] = ()
    provenance: dict = field(default_factory=dict)
    engine_version: str = ENGINE_VERSION
    policy_version: str = POLICY_VERSION

    def __post_init__(self):
        for value in (self.quality, self.confidence, self.coverage):
            if not isfinite(value) or not 0 <= value <= 100:
                raise ValueError("Invalid evidence quality/confidence/coverage")
        if self.score is not None and (not isfinite(self.score) or not 0 <= self.score <= 100):
            raise ValueError("Invalid directional score")
        if self.state == "UNAVAILABLE" and (self.score is not None or self.confidence or self.coverage):
            raise ValueError("Unavailable evidence cannot contribute")

    def as_dict(self):
        result = asdict(self)
        result["family"] = self.family.value
        result["direction"] = ("UNAVAILABLE" if self.score is None else
            "BULLISH" if self.score > 50 else "BEARISH" if self.score < 50 else "NEUTRAL")
        return result


# Reserved family weights, not extra Decision Engine channels. Context/RS/risk
# are not directional constituents here. Shared references never add coverage.
TECHNICAL_BUDGET = {
    Family.TREND_STRUCTURE: .30, Family.MOMENTUM_ACCELERATION: .20,
    Family.VOLUME_PARTICIPATION: .15, Family.BREAKOUT_BASE: .25,
    Family.VOLATILITY_COMPRESSION: .10,
}


def aggregate(families):
    seen_families, facts = set(), set()
    score, confidence, coverage = 50.0, 0.0, 0.0
    for item in families:
        if item.family in seen_families or facts.intersection(item.owner_facts):
            raise ValueError("Duplicate evidence ownership")
        seen_families.add(item.family); facts.update(item.owner_facts)
        weight = TECHNICAL_BUDGET.get(item.family, 0)
        if item.score is not None:
            score += weight * (item.score - 50) * item.confidence / 100
            confidence += weight * item.confidence
            coverage += weight * item.coverage
    return dict(score=score, confidence=confidence, coverage=coverage)
