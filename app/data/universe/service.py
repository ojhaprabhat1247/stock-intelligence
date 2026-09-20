from dataclasses import replace
from datetime import datetime, timedelta, timezone

from .filters import filter_instruments
from .models import UniverseSnapshot, utc_time
from .providers import AngelUniverseProvider


class UniverseService:
    def __init__(self, provider=None, *, clock=None, max_age=timedelta(hours=12)):
        if max_age <= timedelta(0):
            raise ValueError("Universe max_age must be positive")
        self.provider = provider or AngelUniverseProvider()
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.max_age = max_age

    def load(self, *, mode="LIVE", evaluation_time=None, exclude_etfs=True):
        if mode not in {"LIVE", "HISTORICAL_REPLAY"}:
            raise ValueError("Unsupported universe evaluation mode")
        if mode == "HISTORICAL_REPLAY":
            if evaluation_time is None:
                raise ValueError("Historical universe requires an evaluation time")
            utc_time(evaluation_time)
            # Do not even contact a current-only provider for historical runs.
            return UniverseSnapshot((), self.provider.source, "UNAVAILABLE", None, None,
                status="UNAVAILABLE", point_in_time_status="HISTORICAL_UNIVERSE_UNAVAILABLE",
                warnings=("No verified point-in-time membership snapshot; current universe not used",))
        try:
            snapshot = self.provider.load_current()
            now = utc_time(evaluation_time or self.clock())
            observed, available = utc_time(snapshot.observed_at), utc_time(snapshot.available_at)
            if snapshot.status != "AVAILABLE":
                return replace(snapshot, instruments=())
            if observed > available or available > now or now - observed > self.max_age:
                raise ValueError("STALE_OR_FUTURE_UNIVERSE_SNAPSHOT")
            instruments, reasons = filter_instruments(snapshot, now, exclude_etfs=exclude_etfs)
            return replace(snapshot, instruments=instruments, rejected_reasons=reasons,
                status="AVAILABLE" if instruments else "UNAVAILABLE",
                point_in_time_status="CURRENT_ONLY_NOT_SURVIVORSHIP_FREE",
                warnings=snapshot.warnings + (
                    "EQ-series membership is not a complete ETF classification; opaque fund symbols may remain",
                    "Liquidity eligibility unavailable until an authoritative classifier is supplied",))
        except Exception as error:
            reason = ("STALE_OR_FUTURE_UNIVERSE_SNAPSHOT"
                      if isinstance(error, ValueError) and str(error) == "STALE_OR_FUTURE_UNIVERSE_SNAPSHOT"
                      else type(error).__name__)
            return UniverseSnapshot((), self.provider.source, "UNAVAILABLE", None, None,
                status="UNAVAILABLE", warnings=(f"UNIVERSE_PROVIDER_FAILURE: {reason}",))
