from __future__ import annotations

from dataclasses import dataclass

from app.discovery.models import (
    DiscoveryEvidence,
    DiscoveryLane,
    EvidenceFamily,
)


LANE_WEIGHTS = {
    DiscoveryLane.SWING: {
        EvidenceFamily.TECHNICAL_EMERGENCE: 0.35,
        EvidenceFamily.MARKET_RS: 0.20,
        EvidenceFamily.SECTOR_RS: 0.15,
        EvidenceFamily.BUSINESS_TRAJECTORY: 0.15,
        EvidenceFamily.CAPITAL_QUALITY: 0.10,
        EvidenceFamily.CATALYST_SUPPORT: 0.05,
    },
    DiscoveryLane.EMERGING_LEADER: {
        EvidenceFamily.TECHNICAL_EMERGENCE: 0.25,
        EvidenceFamily.MARKET_RS: 0.20,
        EvidenceFamily.SECTOR_RS: 0.15,
        EvidenceFamily.BUSINESS_TRAJECTORY: 0.25,
        EvidenceFamily.CAPITAL_QUALITY: 0.10,
        EvidenceFamily.CATALYST_SUPPORT: 0.05,
    },
    DiscoveryLane.STRUCTURAL: {
        EvidenceFamily.TECHNICAL_EMERGENCE: 0.10,
        EvidenceFamily.MARKET_RS: 0.10,
        EvidenceFamily.SECTOR_RS: 0.10,
        EvidenceFamily.BUSINESS_TRAJECTORY: 0.35,
        EvidenceFamily.CAPITAL_QUALITY: 0.30,
        EvidenceFamily.CATALYST_SUPPORT: 0.05,
    },
}


@dataclass(frozen=True)
class LaneScore:
    score: float
    confidence: float
    coverage: float
    available_families: int


def score_lane(
    lane: DiscoveryLane,
    evidence: tuple[DiscoveryEvidence, ...],
    *,
    evaluation_time,
    strict_replay: bool,
) -> LaneScore:
    weights = LANE_WEIGHTS[lane]
    by_family = {item.family: item for item in evidence}

    deviation = 0.0
    confidence_weighted = 0.0
    coverage = 0.0
    available = 0

    for family, weight in weights.items():
        item = by_family.get(family)
        if item is None or not item.usable_at(evaluation_time, strict_replay):
            continue

        available += 1
        coverage += weight
        effective_confidence = min(item.confidence, item.quality) / 100.0
        effective_score = 50.0 + (float(item.score) - 50.0) * effective_confidence
        deviation += weight * (effective_score - 50.0)
        confidence_weighted += weight * effective_confidence

    score = max(0.0, min(100.0, 50.0 + deviation))
    return LaneScore(
        score=score,
        confidence=max(0.0, min(100.0, confidence_weighted * 100.0)),
        coverage=max(0.0, min(100.0, coverage * 100.0)),
        available_families=available,
    )
