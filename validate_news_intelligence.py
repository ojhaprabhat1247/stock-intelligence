"""Reproducible SYNTHETIC development validation, never live news validation."""
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.analysis.decision_engine import build_decision_engine_result
from app.news.identity import IdentityRegistry
from app.news.models import AffectedEntity, CatalystCoverage, CatalystFact, NewsClaim, NewsItem, SecurityIdentity
from app.news.providers import DevelopmentNewsProvider
from app.news.service import NewsService


def main():
    now = datetime(2026, 9, 19, 10, tzinfo=timezone.utc)
    reports = {}
    for symbol in ("BEL", "RELIANCE"):
        identity = SecurityIdentity("NSE", f"DEV:{symbol}", symbol, f"DEV:COMPANY:{symbol}",
                                    "SYNTHETIC_VALIDATION_IDENTITY_NOT_SECURITY_MASTER")
        entity = AffectedEntity(company_id=identity.company_id, role="DIRECT", provenance="fixture")
        claim = NewsClaim("claim", "event", "fixture event reference", "fixture independence",
            "OPERATIONAL_DISRUPTION", "OPERATIONS_RESUMED" if symbol == "BEL" else "OPERATIONS_HALTED",
            "synthetic operations fact", "MODERATE", "fixture facility scope", "VERIFIED",
            "synthetic primary evidence", "PRIMARY", distinct_basis="synthetic distinct claim",
            horizons=("SHORT_TERM",), entities=(entity,), structured=True)
        original = NewsItem("original", "development", "Synthetic Publisher", "Synthetic operations notice",
            now, now, timestamp_basis="SYNTHETIC_EXACT", timestamp_trusted=True,
            historical_version_available=True, provenance="SYNTHETIC_DEVELOPMENT_ONLY", claims=(claim,))
        copies = tuple(replace(original, item_id=f"copy-{n}") for n in range(20))
        service = NewsService((DevelopmentNewsProvider(copies),), IdentityRegistry((identity,)))
        result = service.analyze(symbol, evaluation_time=now, mode="HISTORICAL_REPLAY")
        overlap = service.analyze(symbol, evaluation_time=now, mode="HISTORICAL_REPLAY",
            catalyst_coverage=CatalystCoverage((CatalystFact("event", identity.company_id, now,
                                                           now, historical_version_available=True),)))
        future = replace(original, item_id="future", published_at=now + timedelta(hours=1))
        dirty = NewsService((DevelopmentNewsProvider((*copies, future, {"item_id": []})),), service.registry)
        dirty_result = dirty.analyze(symbol, evaluation_time=now, mode="HISTORICAL_REPLAY")
        assert result.horizons == dirty_result.horizons
        assert result.metadata["effective_event_count"] == 1
        assert overlap.metadata["effective_event_count"] == 0
        assert result.as_decision_evidence()["data_origins"] == ["DEVELOPMENT_SYNTHETIC"]
        assert result.as_decision_evidence()["production_suitable"] is False
        reports[symbol] = {"validation_kind": "SYNTHETIC_DEVELOPMENT_ONLY", "live_validated": False,
            "news": result.as_decision_evidence(), "overlap": overlap.as_decision_evidence(),
            "future_and_malformed": dirty_result.as_decision_evidence(),
            "decision": build_decision_engine_result({"symbol": symbol}, news_evidence=result.as_decision_evidence())}
    path = Path(__file__).parent / "news_development_validation.json"
    path.write_text(json.dumps(reports, indent=2), encoding="utf-8")
    print(json.dumps({s: {"validation_kind": r["validation_kind"],
        "short": r["news"]["horizons"]["SHORT_TERM"], "effective_events": 1,
        "overlap_events": 0, "future_and_malformed_invariant": True} for s, r in reports.items()}, indent=2))


if __name__ == "__main__":
    main()
