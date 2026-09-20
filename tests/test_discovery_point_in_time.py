from datetime import datetime, timedelta, timezone

from app.discovery.engine import DiscoveryEngine
from app.discovery.models import (
    DiscoveryCandidate,
    DiscoveryEvidence,
    EvidenceFamily,
    EvidenceStatus,
)


def test_future_evidence_is_excluded_in_strict_replay():
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    future = DiscoveryEvidence(
        family=EvidenceFamily.BUSINESS_TRAJECTORY,
        status=EvidenceStatus.AVAILABLE,
        score=100,
        confidence=100,
        quality=100,
        observed_at=now,
        available_at=now + timedelta(days=30),
    )
    candidate = DiscoveryCandidate("ABC", now, (future,))

    strict = DiscoveryEngine().evaluate(candidate, strict_replay=True)
    research = DiscoveryEngine().evaluate(candidate, strict_replay=False)

    assert strict.coverage == 0
    assert research.coverage > 0
    assert research.score > strict.score
