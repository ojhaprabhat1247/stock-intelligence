from datetime import datetime, timezone

from app.discovery.engine import DiscoveryEngine, rank_candidates
from app.discovery.models import (
    DiscoveryCandidate,
    DiscoveryEvidence,
    EvidenceFamily,
    EvidenceStatus,
)


NOW = datetime(2026, 9, 20, tzinfo=timezone.utc)


def evidence(family, score=70):
    return DiscoveryEvidence(
        family=family,
        status=EvidenceStatus.AVAILABLE,
        score=score,
        confidence=100,
        quality=100,
        observed_at=NOW,
        available_at=NOW,
    )


def test_missing_optional_evidence_reduces_coverage_not_forces_reject():
    candidate = DiscoveryCandidate(
        symbol="NEWCO",
        evaluation_time=NOW,
        evidence=(
            evidence(EvidenceFamily.TECHNICAL_EMERGENCE, 75),
            evidence(EvidenceFamily.MARKET_RS, 70),
        ),
    )
    result = DiscoveryEngine().evaluate(candidate)
    assert result.coverage < 100
    assert result.state.value != "BLOCKED"


def test_ranking_is_deterministic_with_symbol_tiebreak():
    a = DiscoveryEngine().evaluate(
        DiscoveryCandidate("BBB", NOW, (evidence(EvidenceFamily.MARKET_RS),))
    )
    b = DiscoveryEngine().evaluate(
        DiscoveryCandidate("AAA", NOW, (evidence(EvidenceFamily.MARKET_RS),))
    )
    ranked = rank_candidates([a, b])
    assert [x.symbol for x in ranked] == ["AAA", "BBB"]
    assert [x.rank for x in ranked] == [1, 2]
