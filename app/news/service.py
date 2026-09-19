"""News orchestration and bounded scan overlay; no global/shared scan state."""
from datetime import datetime, timezone
from dataclasses import replace
from time import monotonic

from app.news.engine import analyze_news
from app.news.identity import IdentityRegistry
from app.news.models import DataOrigin, EvaluationMode, NewsBatch, RetrievalAudit
from app.news.normalizer import text, utc
from app.news.overlap import from_catalyst_evidence
from app.news.providers import (MAX_PROVIDERS, MAX_SCAN_SECONDS, MAX_SCAN_SECURITIES,
                                NewsProviderError, NewsQuery)


class NewsService:
    def __init__(self, providers=(), registry=None):
        if not isinstance(providers, (tuple, list)) or len(providers) > MAX_PROVIDERS:
            raise ValueError("at most four News providers")
        ids = [text(p.provider_id, required=True, limit=128) for p in providers]
        if len(set(ids)) != len(ids):
            raise ValueError("provider IDs must be unique")
        self.providers = tuple(providers)
        self.registry = registry or IdentityRegistry()

    def analyze(self, symbol, *, evaluation_time=None, mode=EvaluationMode.LIVE,
                boundary=None, catalyst_evidence=None, catalyst_coverage=None):
        mode = EvaluationMode(mode)
        if mode == EvaluationMode.HISTORICAL_REPLAY and evaluation_time is None:
            raise ValueError("Historical replay requires evaluation_time")
        cutoff = utc(evaluation_time or datetime.now(timezone.utc))
        if cutoff is None:
            raise ValueError("evaluation_time must be timezone-aware")
        query = NewsQuery(text(symbol, required=True, limit=128), cutoff, mode.value)
        batches = []
        for provider in self.providers:
            origin = getattr(provider, "origin", DataOrigin.UNKNOWN)
            origin = origin if isinstance(origin, DataOrigin) else DataOrigin.UNKNOWN
            if mode == EvaluationMode.HISTORICAL_REPLAY and provider.historical_supported is not True:
                batches.append(NewsBatch(provider.provider_id, state="PROVIDER_UNAVAILABLE",
                                        retrieval=RetrievalAudit(symbol), error_type="HISTORICAL_UNSUPPORTED", origin=origin))
                continue
            try:
                batch = provider.fetch(query)
                if not isinstance(batch, NewsBatch) or batch.provider_id != provider.provider_id:
                    raise NewsProviderError("Invalid provider batch identity")
                batches.append(replace(batch, origin=origin))
            except (NewsProviderError, TimeoutError, ConnectionError, OSError):
                batches.append(NewsBatch(provider.provider_id, state="PROVIDER_UNAVAILABLE",
                                        retrieval=RetrievalAudit(symbol), error_type="PROVIDER_FETCH_FAILED", origin=origin))
        coverage = catalyst_coverage or from_catalyst_evidence(
            catalyst_evidence, self.registry.identities.get(symbol.upper()))
        return analyze_news(batches, symbol=symbol, registry=self.registry, evaluation_time=cutoff,
                            mode=mode, boundary=boundary, catalyst_coverage=coverage)


def apply_news_overlay(scan_result, service, *, evaluation_time=None, mode="LIVE", boundary=None):
    started = monotonic()
    count = 0
    for bucket in ("qualified", "watchlist", "rejected"):
        for record in scan_result.get(bucket, []):
            if count >= MAX_SCAN_SECURITIES or monotonic() - started >= MAX_SCAN_SECONDS:
                record["news_evidence"] = {"available": False, "score": None, "confidence": 0,
                    "state": "SCAN_BUDGET_EXHAUSTED", "horizons": {},
                    "metadata": {"scan_limit": MAX_SCAN_SECURITIES, "scan_seconds": MAX_SCAN_SECONDS}}
            else:
                result = service.analyze(record["symbol"], evaluation_time=evaluation_time,
                    mode=mode, boundary=boundary, catalyst_evidence=record.get("catalyst_evidence"))
                record["news_evidence"] = result.as_decision_evidence()
                count += 1
            record["news_analysis"] = record["news_evidence"]
    return scan_result
