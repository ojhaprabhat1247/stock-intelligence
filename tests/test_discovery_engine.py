from datetime import datetime, timezone

from app.discovery.engine import DiscoveryEngine
from app.discovery.models import (
    DiscoveryCandidate,
    DiscoveryEvidence,
    DiscoveryLane,
    DiscoveryState,
    EvidenceFamily,
    EvidenceStatus,
)


NOW = datetime(2026, 9, 20, tzinfo=timezone.utc)


def ev(family, score):
    return DiscoveryEvidence(
        family=family,
        status=EvidenceStatus.AVAILABLE,
        score=score,
        confidence=90,
        quality=90,
        observed_at=NOW,
        available_at=NOW,
    )


def test_strong_candidate_is_retained():
    candidate = DiscoveryCandidate(
        symbol="abc",
        evaluation_time=NOW,
        evidence=tuple(ev(family, 90) for family in EvidenceFamily),
        execution_state="WAIT_FOR_BREAKOUT",
    )
    result = DiscoveryEngine().evaluate(candidate, lane=DiscoveryLane.EMERGING_LEADER)
    assert result.retained
    assert result.execution_state == "WAIT_FOR_BREAKOUT"
    assert result.state in {DiscoveryState.EMERGING_LEADER, DiscoveryState.HIGH_POTENTIAL}


def test_invalid_core_data_blocks():
    candidate = DiscoveryCandidate(
        symbol="ABC",
        evaluation_time=NOW,
        evidence=(),
        core_data_valid=False,
    )
    result = DiscoveryEngine().evaluate(candidate)
    assert result.state == DiscoveryState.BLOCKED
    assert not result.retained
