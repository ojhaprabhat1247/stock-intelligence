"""Historical universe snapshots, convertible to replay MembershipSnapshots."""
from datetime import timedelta

from app.backtesting.archives import ArchiveError
from app.backtesting.models import MembershipSnapshot, utc
from .ingestion import ingest
from .models import HistoricalUniverseSnapshot, Reason, RecordType, SurvivorshipStatus, VerificationStatus


def snapshot_from_current_universe(universe_id, snapshot):
    """Record the repository's current UniverseSnapshot as CURRENT_ONLY.

    Its membership is dated when it was observed, never earlier.
    """
    if snapshot.observed_at is None:
        raise ArchiveError("CURRENT_UNIVERSE_OBSERVATION_TIME_REQUIRED")
    return HistoricalUniverseSnapshot(universe_id, snapshot.instruments[0].exchange if snapshot.instruments else "NSE",
        snapshot.source, snapshot.version, tuple(i.symbol for i in snapshot.instruments), snapshot.observed_at,
        SurvivorshipStatus.NOT_SURVIVORSHIP_FREE, False, VerificationStatus.CURRENT_ONLY_UNVERIFIED,
        observed_at=snapshot.observed_at, available_at=snapshot.available_at,
        provenance_json={"point_in_time_status": snapshot.point_in_time_status},
        warnings=("CURRENT_MEMBERSHIP_NOT_HISTORICAL",))


class UniverseArchive:
    def __init__(self, store):
        self.store = store

    def ingest(self, records, *, source, now=None):
        return ingest(self.store, RecordType.UNIVERSE, records, source=source, now=now)

    def snapshots(self, universe_id):
        return sorted(self.store.read(RecordType.UNIVERSE, universe_id),
                      key=lambda r: (r.available_at or r.membership_as_of, r.membership_as_of, r.version))

    def _verified(self, universe_id):
        return [s for s in self.snapshots(universe_id) if s.is_verified and s.available_at is not None]

    def snapshot_as_of(self, universe_id, at):
        at = utc(at)
        candidates = [s for s in self._verified(universe_id) if s.eligible_at(at) and s.membership_as_of <= at
                      and (s.valid_until is None or at < s.valid_until)]
        if not candidates:
            raise ArchiveError(Reason.MEMBERSHIP_REQUIRED)
        latest = max((s.available_at, s.membership_as_of) for s in candidates)
        chosen = [s for s in candidates if (s.available_at, s.membership_as_of) == latest]
        if len({s.symbols for s in chosen}) != 1:
            raise ArchiveError(Reason.MEMBERSHIP_REQUIRED)
        return chosen[0]

    def membership_snapshots(self, universe_id, *, until):
        """Each verified snapshot is valid until its successor becomes known.

        The successor's availability is only a dispatch boundary: at any T the
        selected membership is the latest one known and effective by T.
        """
        until = utc(until)
        verified = self._verified(universe_id)
        result = []
        for position, snapshot in enumerate(verified):
            start = max(snapshot.available_at, snapshot.membership_as_of)
            bounds = [b for b in (snapshot.valid_until, until + timedelta(microseconds=1)) if b is not None]
            bounds += [max(s.available_at, s.membership_as_of) for s in verified[position + 1:]]
            end = min(bounds)
            if end <= start:
                continue
            result.append(MembershipSnapshot(snapshot.symbols, snapshot.membership_as_of, start, end, snapshot.source,
                snapshot.version + ":" + snapshot.content_hash[:12], historical_verified=True,
                includes_delisted=snapshot.includes_delisted))
        return tuple(result)
