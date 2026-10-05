"""Historical sector classifications. Current configuration is never backdated."""
from datetime import timedelta

from app.backtesting.archives import ArchiveError
from app.backtesting.models import utc
from .ingestion import ingest
from .models import HistoricalSectorSnapshot, Reason, RecordType, VerificationStatus


def snapshot_from_current_classification(classification, *, exchange="NSE", observed_at):
    """Store a current SectorClassification as CURRENT_ONLY, effective only from
    the time it was observed."""
    observed_at = utc(observed_at)
    return HistoricalSectorSnapshot(classification.symbol, exchange, classification.source, "PROJECT_SECTOR_CONFIG",
        classification.version, classification.sector_id, observed_at, VerificationStatus.CURRENT_ONLY_UNVERIFIED,
        sector_name=classification.sector_name, benchmark=classification.benchmark,
        observed_at=observed_at, available_at=observed_at,
        provenance_json={"point_in_time_status": classification.point_in_time_status},
        warnings=("CURRENT_CLASSIFICATION_NOT_HISTORICAL",))


class SectorArchive:
    def __init__(self, store):
        self.store = store

    def ingest(self, records, *, source, now=None):
        return ingest(self.store, RecordType.SECTOR, records, source=source, now=now)

    def snapshots(self, symbol):
        return sorted(self.store.read(RecordType.SECTOR, symbol.strip().upper()),
                      key=lambda r: (r.available_at or r.valid_from, r.valid_from, r.version))

    def classification_as_of(self, symbol, at):
        at = utc(at)
        candidates = [s for s in self.snapshots(symbol) if s.eligible_at(at) and s.valid_from <= at
                      and (s.valid_until is None or at < s.valid_until)]
        if not candidates:
            raise ArchiveError(Reason.SECTOR_UNAVAILABLE)
        latest = max(s.available_at for s in candidates)
        chosen = {s.sector_id: s for s in candidates if s.available_at == latest}
        if len(chosen) != 1:
            raise ArchiveError("AMBIGUOUS_HISTORICAL_SECTOR")
        return next(iter(chosen.values()))

    def feature_payloads(self, symbols, *, until):
        """Payloads for FeatureArchive(sectors=...); verified records only."""
        until = utc(until)
        payloads = []
        for symbol in sorted({s.strip().upper() for s in symbols}):
            verified = [s for s in self.snapshots(symbol) if s.is_verified and s.available_at is not None and s.benchmark]
            for position, snapshot in enumerate(verified):
                bounds = [b for b in (snapshot.valid_until, until + timedelta(microseconds=1)) if b is not None]
                bounds += [s.available_at for s in verified[position + 1:]]
                end = min(bounds)
                if end <= max(snapshot.valid_from, snapshot.available_at):
                    continue
                payloads.append({"symbol": snapshot.symbol, "sector_id": snapshot.sector_id,
                    "source": snapshot.source, "version": snapshot.version + ":" + snapshot.content_hash[:12],
                    "benchmark": snapshot.benchmark, "observed_at": snapshot.observed_at,
                    "available_at": snapshot.available_at, "valid_from": snapshot.valid_from,
                    "valid_until": end, "historical_verified": True})
        return tuple(payloads)
