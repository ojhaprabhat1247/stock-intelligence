from datetime import datetime, timezone

from app.discovery.engine import DiscoveryEngine
from app.discovery.models import (
    DiscoveryCandidate,
    DiscoveryEvidence,
    EvidenceFamily,
    EvidenceStatus,
)


def test_discovery_does_not_upgrade_execution_state():
    now = datetime(2026, 9, 20, tzinfo=timezone.utc)
    evidence = tuple(
        DiscoveryEvidence(
            family=family,
            status=EvidenceStatus.AVAILABLE,
            score=95,
            confidence=100,
            quality=100,
            observed_at=now,
            available_at=now,
        )
        for family in EvidenceFamily
    )
    result = DiscoveryEngine().evaluate(
        DiscoveryCandidate(
            symbol="ABC",
            evaluation_time=now,
            evidence=evidence,
            execution_state="WATCH",
        )
    )
    assert result.execution_state == "WATCH"
