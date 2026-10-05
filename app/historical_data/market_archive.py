"""Persistent bar vintages behind the existing BarArchive replay contract."""
from dataclasses import dataclass, replace
import json
from typing import ClassVar

import pandas as pd

from app.backtesting.archives import ArchiveError, BarArchive, read_frame
from app.backtesting.models import canonical, digest, utc
from app.backtesting.storage import bar_archive_payload
from app.technical_v2.bars import eligible_bars, timestamp
from .ingestion import ingest
from .models import HistoricalBarVersion, Reason, RecordType, VerificationStatus

CURRENT_DOWNLOAD_WARNING = "HISTORICAL_OBSERVATION_TIME_UNKNOWN"


def bars_from_current_download(symbol, frame, *, exchange, source, interval="1d", price_basis="UNVERIFIED"):
    """A current provider download is CURRENT_ONLY regardless of candle dates.

    observed_at/available_at stay empty: the download time is the only real
    clock and it is not when those candles first became available.
    """
    if not isinstance(frame.index, pd.DatetimeIndex):
        raise ValueError("Timestamped bars required")
    records = []
    for index, row in frame.iterrows():
        values = [row.get(name) for name in ("Open", "High", "Low", "Close", "Volume")]
        values = [None if v is None or pd.isna(v) else float(v) for v in values]
        records.append(HistoricalBarVersion(symbol, exchange, source, interval, index, *values,
            version="current:" + digest([index.isoformat(), values])[:16],
            verification_status=VerificationStatus.CURRENT_ONLY_UNVERIFIED, price_basis=price_basis,
            provenance_json={"acquisition": "CURRENT_PROVIDER_DOWNLOAD"}, warnings=(CURRENT_DOWNLOAD_WARNING,)))
    return tuple(records)


@dataclass(frozen=True)
class VintagedBarArchive(BarArchive):
    """BarArchive holding several vintages per candle.

    as_of keeps, per candle, the latest vintage with observed_at <= available_at
    <= T, then applies the unchanged Technical V2 strict-replay rules. version
    names the vintage stream only, so later vintages cannot alter an earlier
    replay's provenance; prepare_context's eligible_hash identifies content.
    Persisted payloads carry archive_kind=VINTAGED, which RunStorage and the
    runner CLI use to rebuild this class instead of a plain BarArchive.
    """
    ARCHIVE_KIND: ClassVar[str] = "VINTAGED"

    @property
    def content_hash(self):
        return digest(bar_archive_payload(self))

    def as_of(self, contract):
        if self.revision_status != "VERIFIED_ARCHIVED_VERSIONS":
            raise ArchiveError(Reason.BARS_UNVERIFIED)
        cutoff = utc(contract.evaluation_time)
        chosen = {}
        for row in json.loads(self.rows_json):
            if timestamp(row["at"]).date() > timestamp(cutoff).date():
                continue
            try:
                available, observed = utc(row["available_at"]), utc(row["observed_at"])
            except (KeyError, ValueError, TypeError):
                raise ArchiveError("VERSIONED_OBSERVATIONS_REQUIRED") from None
            if not observed <= available <= cutoff:
                continue
            old = chosen.get(row["at"])
            if old is None or available > utc(old["available_at"]):
                chosen[row["at"]] = row
            elif available == utc(old["available_at"]) and old != row:
                raise ArchiveError(Reason.CONFLICTING_EQUAL_VERSION)
        if not chosen:
            raise ArchiveError("NO_BARS_AVAILABLE_AS_OF")
        rows = [chosen[k] for k in sorted(chosen, key=lambda k: pd.Timestamp(k))]
        return eligible_bars(read_frame(canonical(rows)), replace(contract, provider=self.source))


class MarketArchive:
    def __init__(self, store):
        self.store = store

    def ingest(self, records, *, source, now=None):
        return ingest(self.store, RecordType.BAR, records, source=source, now=now)

    def versions(self, symbol, *, source=None, interval="1d", start=None, end=None):
        result = [r for r in self.store.read(RecordType.BAR, symbol.strip().upper())
                  if r.interval == interval and (source is None or r.source == source)
                  and (start is None or r.event_date() >= str(start)) and (end is None or r.event_date() <= str(end))]
        return sorted(result, key=lambda r: (r.event_time, r.available_at or utc("1970-01-01T00:00:00+00:00"), r.content_hash))

    def latest_as_of(self, symbol, at, *, source=None, interval="1d"):
        """Latest eligible vintage per candle at T; future vintages are invisible."""
        at = utc(at)
        chosen = {}
        for record in self.versions(symbol, source=source, interval=interval):
            if not record.eligible_at(at) or pd.Timestamp(record.event_time).date() > at.date():
                continue
            old = chosen.get(record.event_time)
            if old is None or record.available_at > old.available_at:
                chosen[record.event_time] = record
            elif record.available_at == old.available_at and record.values() != old.values():
                raise ArchiveError(Reason.CONFLICTING_EQUAL_VERSION)
        return tuple(chosen[k] for k in sorted(chosen))

    def to_bar_archive(self, symbol, *, source=None, interval="1d"):
        """Verified vintages only. Without them the archive stays unverified so
        BarArchive.as_of fails closed with HISTORICAL_BAR_VERSIONS_UNVERIFIED."""
        records = self.versions(symbol, source=source, interval=interval)
        if not records:
            raise ArchiveError(Reason.BARS_UNAVAILABLE)
        sources = {r.source for r in records}
        if len(sources) > 1:
            raise ArchiveError("AMBIGUOUS_BAR_SOURCE")
        verified = [r for r in records if r.is_verified]
        if not verified:
            rows = records
            index = pd.DatetimeIndex([pd.Timestamp(r.event_time) for r in rows])
            data = {name: [getattr(r, name.lower()) for r in rows] for name in ("Open", "High", "Low", "Close", "Volume")}
            version = "current:" + digest(sorted(r.content_hash for r in rows))[:24]
            return BarArchive.from_frame(symbol, pd.DataFrame(data, index=index), source=sources.pop(),
                version=version, revision_status="UNVERIFIED_CURRENT_VINTAGE", price_basis="UNVERIFIED",
                comparable_prices_verified=False)
        bases = {r.price_basis for r in verified}
        if len(bases) != 1:
            raise ArchiveError("MIXED_PRICE_BASIS")
        source = sources.pop()
        rows = [{"at": pd.Timestamp(r.event_time).isoformat(), "Open": r.open, "High": r.high, "Low": r.low,
                 "Close": r.close, "Volume": r.volume, "observed_at": r.observed_at.isoformat(),
                 "available_at": r.available_at.isoformat()} for r in verified]
        return VintagedBarArchive(symbol.strip().upper(), source, f"historical-archive:{source}:{interval}",
            canonical(rows), revision_status="VERIFIED_ARCHIVED_VERSIONS", price_basis=bases.pop(),
            comparable_prices_verified=all(r.comparable_prices_verified for r in verified))
