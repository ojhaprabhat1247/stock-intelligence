"""Provider boundary plus explicitly development-only bounded in-memory provider.

No network, URL following, article enrichment or authentication is implemented.
Future remote adapters must enforce their own transport deadline/byte limits.
"""
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
import json
from pathlib import Path

from app.news.models import DataOrigin, NewsBatch, RetrievalAudit

MAX_PAGES = 4
PAGE_SIZE = 50
MAX_ITEMS = MAX_PAGES * PAGE_SIZE
MAX_PROVIDERS = 4
MAX_SCAN_SECURITIES = 50
MAX_SCAN_SECONDS = 10.0
MAX_FIXTURE_BYTES = 2 * 1024 * 1024
MAX_CANDIDATES = 1000


@dataclass(frozen=True)
class NewsQuery:
    symbol: str
    evaluation_time: datetime
    mode: str
    filter: str = "SECURITY_ONLY"
    max_pages: int = MAX_PAGES
    page_size: int = PAGE_SIZE


class NewsProviderError(RuntimeError):
    """Adapter failures; exception messages are never copied to audit."""


class NewsProvider(Protocol):
    provider_id: str
    historical_supported: bool

    def fetch(self, query: NewsQuery) -> NewsBatch: ...


class DevelopmentNewsProvider:
    """Already-loaded fixture records, never represented as captured/live news."""
    historical_supported = True

    @property
    def origin(self):
        return DataOrigin.DEVELOPMENT_SYNTHETIC

    def __init__(self, items=(), *, provider_id="development", coverage_known=False):
        if not isinstance(items, (tuple, list)) or len(items) > MAX_CANDIDATES:
            raise ValueError("development fixture must contain at most 1000 records")
        self.items = tuple(items)
        self.provider_id = provider_id
        self.coverage_known = coverage_known

    def fetch(self, query):
        count = min(len(self.items), MAX_ITEMS)
        pages = max(1, (count + PAGE_SIZE - 1) // PAGE_SIZE)
        # Transfer bounded candidates to the shared engine admission boundary.
        # Only it has the complete public/system replay boundary and validation.
        return NewsBatch(self.provider_id, self.items,
            "VALID_EVIDENCE" if count else "CHECKED_EMPTY",
            RetrievalAudit(query.symbol, pages_requested=pages, pages_completed=pages,
                pagination_complete=True,
                provider_coverage="KNOWN" if self.coverage_known else "UNKNOWN",
                truncated=False), origin=self.origin)

    @classmethod
    def from_json(cls, path):
        """Explicit local fixture loading; two MiB hard read limit, no URL I/O."""
        with Path(path).open("rb") as stream:
            payload = stream.read(MAX_FIXTURE_BYTES + 1)
        if len(payload) > MAX_FIXTURE_BYTES:
            raise ValueError("fixture exceeds 2 MiB")
        try:
            data = json.loads(payload)
        except (ValueError, RecursionError) as error:
            raise ValueError("invalid fixture JSON") from error
        if not isinstance(data, dict) or data.get("validation_kind") != "SYNTHETIC_DEVELOPMENT_ONLY":
            raise ValueError("fixture must be explicitly labeled synthetic development data")
        return cls(data.get("items"), provider_id="development")
