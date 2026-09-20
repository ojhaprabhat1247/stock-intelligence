from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from math import isfinite
from typing import Any, Mapping


DISCOVERY_SCHEMA_VERSION = "discovery-schema-v1.0"
DISCOVERY_POLICY_VERSION = "discovery-policy-v1.0"
DISCOVERY_ENGINE_VERSION = "discovery-v1.0"


class DiscoveryLane(str, Enum):
    SWING = "SWING"
    EMERGING_LEADER = "EMERGING_LEADER"
    STRUCTURAL = "STRUCTURAL"


class DiscoveryState(str, Enum):
    EMERGING_LEADER = "EMERGING_LEADER"
    HIGH_POTENTIAL = "HIGH_POTENTIAL"
    EARLY_IMPROVEMENT = "EARLY_IMPROVEMENT"
    WATCH = "WATCH"
    LOW_EVIDENCE = "LOW_EVIDENCE"
    REJECTED = "REJECTED"
    BLOCKED = "BLOCKED"


class EvidenceFamily(str, Enum):
    TECHNICAL_EMERGENCE = "TECHNICAL_EMERGENCE"
    MARKET_RS = "MARKET_RS"
    SECTOR_RS = "SECTOR_RS"
    BUSINESS_TRAJECTORY = "BUSINESS_TRAJECTORY"
    CAPITAL_QUALITY = "CAPITAL_QUALITY"
    CATALYST_SUPPORT = "CATALYST_SUPPORT"


class EvidenceStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    BLOCKED = "BLOCKED"


def _bounded(value: float, name: str) -> float:
    value = float(value)
    if not isfinite(value) or not 0.0 <= value <= 100.0:
        raise ValueError(f"{name} must be finite and within [0, 100].")
    return value


@dataclass(frozen=True)
class DiscoveryEvidence:
    family: EvidenceFamily
    status: EvidenceStatus
    score: float | None = None
    confidence: float = 0.0
    quality: float = 0.0
    observed_at: datetime | None = None
    available_at: datetime | None = None
    source: str | None = None
    reason: str | None = None
    details: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.status == EvidenceStatus.AVAILABLE and self.score is None:
            raise ValueError("Available evidence requires a score.")
        if self.status != EvidenceStatus.AVAILABLE and self.score is not None:
            raise ValueError("Unavailable/blocked evidence cannot carry a score.")
        if self.score is not None:
            _bounded(self.score, "score")
        _bounded(self.confidence, "confidence")
        _bounded(self.quality, "quality")
        if self.available_at and self.observed_at and self.available_at < self.observed_at:
            raise ValueError("available_at cannot precede observed_at.")

    def usable_at(self, evaluation_time: datetime, strict_replay: bool) -> bool:
        if self.status != EvidenceStatus.AVAILABLE:
            return False
        if not strict_replay:
            return True
        return self.available_at is not None and self.available_at <= evaluation_time


@dataclass(frozen=True)
class DiscoveryResult:
    symbol: str
    lane: DiscoveryLane
    evaluation_time: datetime
    state: DiscoveryState
    score: float
    confidence: float
    coverage: float
    retained: bool
    rank: int | None = None
    why_now: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    evidence: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    execution_state: str | None = None
    engine_version: str = DISCOVERY_ENGINE_VERSION
    policy_version: str = DISCOVERY_POLICY_VERSION
    schema_version: str = DISCOVERY_SCHEMA_VERSION


@dataclass(frozen=True)
class DiscoveryCandidate:
    symbol: str
    evaluation_time: datetime
    evidence: tuple[DiscoveryEvidence, ...]
    core_data_valid: bool = True
    severe_risk: bool = False
    severe_illiquidity: bool = False
    execution_state: str | None = None
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Make the scoring input explicit, unique, and order-independent."""
        symbol = self.symbol.strip().upper() if isinstance(self.symbol, str) else ""
        if not symbol:
            raise ValueError("Candidate symbol cannot be empty.")
        if (
            not isinstance(self.evaluation_time, datetime)
            or self.evaluation_time.tzinfo is None
            or self.evaluation_time.utcoffset() is None
        ):
            raise ValueError("evaluation_time must be timezone-aware.")

        seen: set[EvidenceFamily] = set()
        normalized: list[DiscoveryEvidence] = []
        for item in self.evidence:
            if not isinstance(item, DiscoveryEvidence):
                raise ValueError("Candidate evidence must contain DiscoveryEvidence items.")
            if item.family in seen:
                raise ValueError(f"Duplicate discovery evidence family: {item.family.value}")
            seen.add(item.family)
            normalized.append(item)

        # A canonical family order makes serialized evidence and why-now reasons
        # stable even when callers supply the same evidence in another order.
        object.__setattr__(self, "symbol", symbol)
        object.__setattr__(
            self,
            "evidence",
            tuple(sorted(normalized, key=lambda item: item.family.value)),
        )
