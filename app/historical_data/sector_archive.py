"""Historical sector classifications. Current configuration is never backdated.

Resolution at replay time T (per symbol and classification scheme):
- only verified snapshots with observed_at <= available_at <= T are eligible;
- a snapshot explicitly revised (provenance revision_of, same source and
  scheme, strictly later availability) by an eligible revision is withdrawn;
- remaining snapshots valid at T (valid_from <= T < valid_until) compete; a
  snapshot is superseded by a successor with a later valid_from that is not
  less available (a causal reclassification);
- if the unsuperseded snapshots disagree on (sector_id, benchmark) the result
  is AMBIGUOUS_HISTORICAL_SECTOR. Nothing is silently picked.
Schemes are never mixed: without an explicit scheme, candidates from more than
one scheme are AMBIGUOUS_SECTOR_SCHEME.
"""
from datetime import timedelta

from app.backtesting.archives import ArchiveError
from app.backtesting.models import utc
from .ingestion import ingest
from .models import HistoricalSectorSnapshot, Reason, RecordType, VerificationStatus

AMBIGUOUS_SECTOR = "AMBIGUOUS_HISTORICAL_SECTOR"
AMBIGUOUS_SCHEME = "AMBIGUOUS_SECTOR_SCHEME"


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


def revision_of(snapshot):
    return snapshot.provenance.get("revision_of")


def revises(new, old):
    """Explicit, causal correction of ``old`` by ``new``."""
    return (new.source == old.source and new.scheme == old.scheme and revision_of(new) == old.version
            and new.available_at > old.available_at)


def succeeds(new, old):
    """Causal reclassification: a later effective date, published no earlier than ``old``."""
    return new.scheme == old.scheme and new.valid_from > old.valid_from and new.available_at >= old.available_at


def classification_key(snapshot):
    return snapshot.sector_id, snapshot.benchmark


def _valid(snapshot, at):
    return snapshot.valid_from <= at and (snapshot.valid_until is None or at < snapshot.valid_until)


def resolve(snapshots, at):
    """The one classification in force at T, or ArchiveError (unavailable / ambiguous)."""
    eligible = [s for s in snapshots if s.eligible_at(at)]
    withdrawn = {o.content_hash for o in eligible for n in eligible if revises(n, o)}
    candidates = [s for s in eligible if s.content_hash not in withdrawn and _valid(s, at)]
    if not candidates:
        raise ArchiveError(Reason.SECTOR_UNAVAILABLE)
    if len({s.scheme for s in candidates}) > 1:
        raise ArchiveError(AMBIGUOUS_SCHEME)
    current = [c for c in candidates if not any(succeeds(o, c) for o in candidates if o is not c)]
    if len({classification_key(c) for c in current}) != 1:
        raise ArchiveError(AMBIGUOUS_SECTOR)
    return max(current, key=lambda s: (s.available_at, s.content_hash))


class SectorArchive:
    def __init__(self, store):
        self.store = store

    def ingest(self, records, *, source, now=None):
        return ingest(self.store, RecordType.SECTOR, records, source=source, now=now)

    def snapshots(self, symbol):
        return sorted(self.store.read(RecordType.SECTOR, symbol.strip().upper()),
                      key=lambda r: (r.available_at or r.valid_from, r.valid_from, r.version))

    def _verified(self, symbol, scheme):
        return [s for s in self.snapshots(symbol) if s.is_verified and s.available_at is not None
                and (scheme is None or s.scheme == scheme)]

    def classification_as_of(self, symbol, at, *, scheme=None):
        return resolve(self._verified(symbol, scheme), utc(at))

    def timeline(self, symbol, *, until, scheme=None):
        """Piecewise-constant resolution up to ``until``: [{start, end, snapshot|None, state}].

        Every boundary where resolution can change (availability, valid_from,
        valid_until) is evaluated with resolve(), so the timeline is exactly
        what classification_as_of returns at each instant. Unavailable spans are omitted.
        """
        until = utc(until)
        records = self._verified(symbol, scheme)
        end_all = until + timedelta(microseconds=1)
        points = sorted({t for s in records for t in (s.available_at, s.valid_from, s.valid_until)
                         if t is not None and t <= until})
        segments = []
        for position, start in enumerate(points):
            end = points[position + 1] if position + 1 < len(points) else end_all
            try:
                snapshot, state = resolve(records, start), "RESOLVED"
            except ArchiveError as error:
                snapshot, state = None, str(error)
            if state == Reason.SECTOR_UNAVAILABLE:
                continue
            last = segments[-1] if segments else None
            if (last and last["end"] == start and last["state"] == state
                    and (last["snapshot"] or None) is not None and snapshot is not None
                    and last["snapshot"].content_hash == snapshot.content_hash):
                last["end"] = end
            elif last and last["end"] == start and state != "RESOLVED" and last["state"] == state:
                last["end"] = end
            else:
                segments.append({"start": start, "end": end, "snapshot": snapshot, "state": state})
        return segments

    def feature_payloads(self, symbols, *, until, scheme=None):
        """Payloads for FeatureArchive(sectors=...); verified records with a verified benchmark only.

        Each payload window is a timeline segment, so a successor or correction
        ends its predecessor only from its own causal start. Segments without a
        benchmark yield no payload (sector RS stays unavailable; nothing is
        substituted). Any ambiguous segment fails closed for the whole build.
        """
        until = utc(until)
        payloads = []
        for symbol in sorted({s.strip().upper() for s in symbols}):
            for segment in self.timeline(symbol, until=until, scheme=scheme):
                if segment["state"] != "RESOLVED":
                    raise ArchiveError(segment["state"])
                snapshot = segment["snapshot"]
                if not snapshot.benchmark:
                    continue
                payloads.append({"symbol": snapshot.symbol, "sector_id": snapshot.sector_id,
                    "source": snapshot.source, "version": snapshot.version + ":" + snapshot.content_hash[:12],
                    "benchmark": snapshot.benchmark, "observed_at": snapshot.observed_at,
                    "available_at": snapshot.available_at, "valid_from": segment["start"],
                    "valid_until": segment["end"], "historical_verified": True})
        return tuple(payloads)
