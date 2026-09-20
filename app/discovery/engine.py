from __future__ import annotations

from dataclasses import replace

from app.discovery.models import (
    DiscoveryCandidate,
    DiscoveryLane,
    DiscoveryResult,
    DiscoveryState,
    EvidenceFamily,
)
from app.discovery.scoring import score_lane


def _state_for(
    candidate: DiscoveryCandidate,
    lane: DiscoveryLane,
    score,
    evidence,
    *,
    strict_replay: bool,
):
    if not candidate.core_data_valid:
        return DiscoveryState.BLOCKED, False, ("INVALID_CORE_DATA",)

    if candidate.severe_risk or candidate.severe_illiquidity:
        return DiscoveryState.REJECTED, False, (
            "SEVERE_RISK" if candidate.severe_risk else "SEVERE_ILLIQUIDITY",
        )

    by_family = {
        item.family: item
        for item in evidence
        if item.usable_at(candidate.evaluation_time, strict_replay)
    }
    business = by_family.get(EvidenceFamily.BUSINESS_TRAJECTORY)
    technical = by_family.get(EvidenceFamily.TECHNICAL_EMERGENCE)

    # These are lane-specific qualification gates, not execution decisions.
    # They stop supportive RS/capital/catalyst evidence from masking a clearly
    # broken short-/intermediate-term technical setup, while still allowing
    # genuinely missing optional evidence to reduce coverage rather than reject.
    if lane in {DiscoveryLane.SWING, DiscoveryLane.EMERGING_LEADER}:
        if technical is None:
            return DiscoveryState.LOW_EVIDENCE, True, ("TECHNICAL_CORE_UNAVAILABLE",)
        if (
            technical.score is not None
            and technical.score < 25.0
            and min(technical.confidence, technical.quality) >= 50.0
        ):
            return DiscoveryState.REJECTED, False, ("WEAK_TECHNICAL_CORE",)

    if lane == DiscoveryLane.STRUCTURAL and business is None:
        return DiscoveryState.LOW_EVIDENCE, True, ("BUSINESS_CORE_UNAVAILABLE",)

    # Structural research is allowed to retain turnarounds, but clearly weak,
    # verified business evidence cannot be promoted into a high-potential state.
    weak_structural_business = bool(
        lane == DiscoveryLane.STRUCTURAL
        and business is not None
        and business.score is not None
        and business.score < 25.0
        and min(business.confidence, business.quality) >= 50.0
        and not business.details.get("turnaround")
        and not business.details.get("acceleration")
    )

    if score.coverage < 35.0:
        return DiscoveryState.LOW_EVIDENCE, True, ("LOW_EVIDENCE_COVERAGE",)

    business_turnaround = bool(
        business
        and business.details.get("turnaround")
    )
    business_acceleration = bool(
        business
        and business.details.get("acceleration")
    )

    if score.score >= 75.0 and score.coverage >= 60.0 and score.confidence >= 45.0:
        if weak_structural_business:
            return DiscoveryState.WATCH, True, ("WEAK_STRUCTURAL_BUSINESS_CORE",)
        if lane == DiscoveryLane.EMERGING_LEADER:
            return DiscoveryState.EMERGING_LEADER, True, ()
        return DiscoveryState.HIGH_POTENTIAL, True, ()

    if score.score >= 62.0:
        if weak_structural_business:
            return DiscoveryState.WATCH, True, ("WEAK_STRUCTURAL_BUSINESS_CORE",)
        return DiscoveryState.HIGH_POTENTIAL, True, ()

    if business_turnaround or business_acceleration:
        if score.score >= 58.0:
            return DiscoveryState.EARLY_IMPROVEMENT, True, ()

    if score.score >= 48.0:
        return DiscoveryState.WATCH, True, ()

    return DiscoveryState.WATCH, False, ("BELOW_RETENTION_THRESHOLD",)


def _why_now(evidence):
    reasons = []
    for item in evidence:
        if item.score is None:
            continue
        if item.score >= 70.0:
            reasons.append(f"{item.family.value}: supportive ({item.score:.1f})")
        elif item.score <= 30.0:
            reasons.append(f"{item.family.value}: weak ({item.score:.1f})")
    return tuple(reasons[:6])


class DiscoveryEngine:
    def evaluate(
        self,
        candidate: DiscoveryCandidate,
        *,
        lane: DiscoveryLane = DiscoveryLane.EMERGING_LEADER,
        strict_replay: bool = False,
    ) -> DiscoveryResult:
        symbol = candidate.symbol.strip().upper()
        if not symbol:
            raise ValueError("Candidate symbol cannot be empty.")

        lane_score = score_lane(
            lane,
            candidate.evidence,
            evaluation_time=candidate.evaluation_time,
            strict_replay=strict_replay,
        )

        state, retained, state_warnings = _state_for(
            candidate,
            lane,
            lane_score,
            candidate.evidence,
            strict_replay=strict_replay,
        )

        evidence_output = {
            item.family.value: {
                "status": item.status.value,
                "score": item.score,
                "confidence": item.confidence,
                "quality": item.quality,
                "source": item.source,
                "reason": item.reason,
                "observed_at": item.observed_at.isoformat() if item.observed_at else None,
                "available_at": item.available_at.isoformat() if item.available_at else None,
                "details": dict(item.details),
            }
            for item in candidate.evidence
        }

        return DiscoveryResult(
            symbol=symbol,
            lane=lane,
            evaluation_time=candidate.evaluation_time,
            state=state,
            score=lane_score.score,
            confidence=lane_score.confidence,
            coverage=lane_score.coverage,
            retained=retained,
            why_now=_why_now(candidate.evidence),
            warnings=tuple(candidate.warnings) + tuple(state_warnings),
            evidence=evidence_output,
            execution_state=candidate.execution_state,
        )


def rank_candidates(results: list[DiscoveryResult]) -> list[DiscoveryResult]:
    symbols = [item.symbol for item in results]
    if len(symbols) != len(set(symbols)):
        raise ValueError("Discovery ranking requires one result per symbol.")
    ordered = sorted(
        results,
        key=lambda item: (
            -float(item.score),
            -float(item.coverage),
            item.symbol,
        ),
    )
    return [
        replace(item, rank=index)
        for index, item in enumerate(ordered, start=1)
    ]
