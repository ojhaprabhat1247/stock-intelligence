from datetime import datetime, timezone

import pytest

from app.discovery.models import DiscoveryEvidence, EvidenceFamily, EvidenceStatus


def test_available_evidence_requires_score():
    with pytest.raises(ValueError):
        DiscoveryEvidence(
            family=EvidenceFamily.MARKET_RS,
            status=EvidenceStatus.AVAILABLE,
        )


def test_score_must_be_bounded():
    with pytest.raises(ValueError):
        DiscoveryEvidence(
            family=EvidenceFamily.MARKET_RS,
            status=EvidenceStatus.AVAILABLE,
            score=101,
        )


def test_strict_replay_requires_available_at():
    item = DiscoveryEvidence(
        family=EvidenceFamily.MARKET_RS,
        status=EvidenceStatus.AVAILABLE,
        score=70,
        confidence=80,
        quality=80,
    )
    now = datetime.now(timezone.utc)
    assert not item.usable_at(now, strict_replay=True)
    assert item.usable_at(now, strict_replay=False)
