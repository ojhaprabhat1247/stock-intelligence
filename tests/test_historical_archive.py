from dataclasses import FrozenInstanceError, asdict, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import gzip
import json
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

from app.backtesting import runner
from app.backtesting.archives import ArchiveError, BarArchive, FeatureArchive, prepare_context, universe_at
from app.backtesting.models import ReplayRequest, UniverseMode, canonical, digest
from app.backtesting.storage import RunStorage, bar_archive_from_payload, bar_archive_payload, load_bar_archive
from app.backtesting.replay import replay
from app.backtesting.runner import load_feature_bundle, run_backtest
from app.data.universe.models import UniverseInstrument, UniverseSnapshot
from app.data.universe.sectors import SectorClassification
from app.fundamentals.models import FundamentalAnalysis, FundamentalHistory
from app.historical_data import (ArchiveCorruptionError, ArchiveStore, CorporateActionEvent, HistoricalBarVersion,
    HistoricalFundamentalRevision, HistoricalSectorSnapshot, HistoricalUniverseSnapshot, Reason, RecordType,
    SurvivorshipStatus, VerificationStatus)
from app.historical_data.backtesting_adapter import archive_status, build_feature_archive, feature_bundle, membership_snapshots
from app.historical_data.corporate_actions import CorporateActionLedger
from app.historical_data.fundamental_archive import FundamentalArchive
from app.historical_data.market_archive import MarketArchive, VintagedBarArchive, bars_from_current_download
from app.historical_data.sector_archive import SectorArchive, snapshot_from_current_classification
from app.historical_data.universe_archive import UniverseArchive, snapshot_from_current_universe
from app.technical_v2.bars import BarContract

VERIFIED = VerificationStatus.VERIFIED_POINT_IN_TIME
CURRENT = VerificationStatus.CURRENT_ONLY_UNVERIFIED
NOW = datetime(2026, 10, 5, tzinfo=timezone.utc)
SOURCE = "SYNTHETIC_VENDOR"
BASIS = {"verification_basis": "FIXTURE_VENDOR_VINTAGE_LOG"}
BASELINE = "fbcfb0d"


@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr("app.technical_v2.bars.is_trading_day", lambda d, e: d.weekday() < 5)
    monkeypatch.setattr("app.technical_v2.bars.get_special_session", lambda d, e: None)
    monkeypatch.setattr("app.technical_v2.bars.get_calendar", lambda e, y: {
        "verified": True, "verified_at": "2025-01-01T00:00:00+00:00", "source": "SYNTHETIC_CALENDAR"})
    monkeypatch.setattr("app.backtesting.labels.is_trading_day", lambda d, e: d.weekday() < 5)


@pytest.fixture
def store(tmp_path):
    return ArchiveStore(tmp_path / "archive")


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc) if "+" not in text else datetime.fromisoformat(text)


def bar(day="2026-01-05", close=100., available=None, version="v1", symbol="TEST",
        status=VERIFIED, **changes):
    available = available or f"{day}T10:01:00+00:00"
    verified = status == VERIFIED
    values = dict(observed_at=available, available_at=available, price_basis="SYNTHETIC_COMPARABLE",
        comparable_prices_verified=verified, provenance_json=BASIS if verified else {})
    values.update(changes)
    return HistoricalBarVersion(symbol, "NSE", SOURCE, "1d", day, close - .1, close + 1, close - 1, close, 1000.,
                                version, status, **values)


def revision(available="2025-05-01T12:00:00+00:00", revenue=120., rid="FY2025-original", kind="ORIGINAL",
             period="FY2025", start="2024-04-01", end="2025-03-31", status=VERIFIED, symbol="TEST", **changes):
    values = dict(availability_basis="VERIFIED_PUBLICATION", published_at="2025-05-01T12:00:00+00:00",
        revised_at=available if kind != "ORIGINAL" else None, observed_at=available, available_at=available,
        provenance_json=BASIS if status == VERIFIED else {})
    values.update(changes)
    return HistoricalFundamentalRevision(symbol, "NSE", "SYNTHETIC_FILINGS", period, "ANNUAL", start, end, rid, kind,
        "CONSOLIDATED", "INR", "https://example.test/filing", {"revenue": revenue, "pat": revenue / 10, "eps": 10.,
        "cfo": revenue / 9, "capex": 2., "total_equity": 100., "total_debt": 10.}, status, **values)


def action(available="2025-06-01T12:00:00+00:00", ex="2025-07-01", status=VERIFIED, action_id="split-1", **changes):
    values = dict(announced_at=available, observed_at=available, available_at=available, ratio_from=1., ratio_to=2.,
                  provenance_json=BASIS if status == VERIFIED else {})
    values.update(changes)
    return CorporateActionEvent("TEST", "NSE", "SYNTHETIC_ACTIONS", action_id, "SPLIT", ex, status, **values)


def universe(symbols=("AAA", "BBB"), as_of="2025-01-01T00:00:00+00:00", available="2025-01-02T00:00:00+00:00",
             version="u1", status=VERIFIED, delisted=True, **changes):
    values = dict(observed_at=available, available_at=available, provenance_json=BASIS if status == VERIFIED else {})
    values.update(changes)
    survivorship = (SurvivorshipStatus.SURVIVORSHIP_FREE_VERIFIED if delisted and status == VERIFIED
                    else SurvivorshipStatus.NOT_SURVIVORSHIP_FREE)
    return HistoricalUniverseSnapshot("NIFTY_TEST", "NSE", "SYNTHETIC_INDEX", version, symbols, as_of, survivorship,
                                      delisted, status, **values)


def sector(available="2025-01-02T00:00:00+00:00", sector_id="IT", version="s1", status=VERIFIED, **changes):
    values = dict(benchmark="^CNXIT", observed_at=available, available_at=available,
                  provenance_json=BASIS if status == VERIFIED else {})
    values.update(changes)
    return HistoricalSectorSnapshot("TEST", "NSE", "SYNTHETIC_SECTORS", "SYNTHETIC_SCHEME", version, sector_id,
                                    "2025-01-01T00:00:00+00:00", status, **values)


def reasons(result):
    return set(result.rejection_reasons)


# ---- market vintages ---------------------------------------------------------------------------------------

def test_immutable_market_vintage(store):
    market = MarketArchive(store)
    first = bar()
    market.ingest([first], source=SOURCE, now=NOW)
    path = store._file(RecordType.BAR, "TEST")
    before = path.read_bytes()
    market.ingest([bar(close=101., available="2026-02-01T00:00:00+00:00", version="v2")], source=SOURCE, now=NOW)
    assert path.read_bytes().startswith(before)
    assert market.versions("TEST")[0] == replace(first, ingested_at=NOW)
    assert market.latest_as_of("TEST", "2026-01-20T00:00:00+00:00")[0].close == 100.
    with pytest.raises(FrozenInstanceError):
        first.close = 1.


def test_future_vintage_excluded(store):
    market = MarketArchive(store)
    market.ingest([bar(), bar(close=105., available="2026-03-01T00:00:00+00:00", version="v2"),
                   bar(day="2026-01-06", available="2026-03-01T00:00:00+00:00")], source=SOURCE, now=NOW)
    selected = market.latest_as_of("TEST", "2026-02-01T00:00:00+00:00")
    assert [(r.event_date(), r.close) for r in selected] == [("2026-01-05", 100.)]


def test_latest_eligible_vintage_selected_independent_of_input_order(store, tmp_path):
    items = [bar(), bar(close=101., available="2026-02-01T00:00:00+00:00", version="v2"),
             bar(close=102., available="2026-04-01T00:00:00+00:00", version="v3")]
    other = ArchiveStore(tmp_path / "other")
    MarketArchive(store).ingest(items, source=SOURCE, now=NOW)
    MarketArchive(other).ingest(items[::-1], source=SOURCE, now=NOW)
    for s in (store, other):
        assert MarketArchive(s).latest_as_of("TEST", "2026-03-01T00:00:00+00:00")[0].version == "v2"
        assert MarketArchive(s).latest_as_of("TEST", "2026-05-01T00:00:00+00:00")[0].version == "v3"


def test_conflicting_equal_version_records_rejected(store):
    result = MarketArchive(store).ingest([bar(), bar(close=99., version="v1-other"), bar(close=98.)],
                                         source=SOURCE, now=NOW)
    assert len(result.accepted) == 1 and result.rejection_reasons == (Reason.CONFLICTING_EQUAL_VERSION,) * 2
    assert {row["reason"] for row in store.quarantined(RecordType.BAR)} == {Reason.CONFLICTING_EQUAL_VERSION}


def test_current_download_cannot_become_verified_historical_vintage(store):
    frame = pd.DataFrame({"Open": [10., 11.], "High": [12., 12.], "Low": [9., 10.], "Close": [11., 11.5],
                          "Volume": [5., 6.]}, index=pd.DatetimeIndex(["2019-01-02", "2019-01-03"]))
    records = bars_from_current_download("TEST", frame, exchange="NSE", source=SOURCE)
    assert all(r.verification_status == CURRENT and r.available_at is None for r in records)
    market = MarketArchive(store)
    market.ingest(records, source=SOURCE, now=NOW)
    assert market.latest_as_of("TEST", NOW) == ()
    archive = market.to_bar_archive("TEST")
    assert archive.revision_status != "VERIFIED_ARCHIVED_VERSIONS" and not archive.comparable_prices_verified
    from app.technical_v2.bars import BarContract
    with pytest.raises(ArchiveError, match=Reason.BARS_UNVERIFIED):
        archive.as_of(BarContract("1d", NOW, "SESSION_DATE", "STRICT_REPLAY", "NSE"))
    backdated = market.ingest([bar(day="2019-01-02", available="2019-01-02T10:01:00+00:00", provenance_json={}),
                               bar(day="2019-01-03", status=CURRENT, comparable_prices_verified=True,
                                   observed_at=None, available_at=None)], source=SOURCE, now=NOW)
    assert backdated.rejection_reasons == (Reason.UNVERIFIABLE_BACKDATED,) * 2


@pytest.mark.parametrize("record,reason", [
    (lambda: replace(bar(), high=99.), Reason.IMPOSSIBLE_OHLC),
    (lambda: replace(bar(), low=-1.), Reason.IMPOSSIBLE_OHLC),
    (lambda: bar(observed_at="2026-01-06T00:00:00+00:00"), Reason.OBSERVED_AFTER_AVAILABLE),
    (lambda: bar(available="2027-01-01T00:00:00+00:00"), Reason.FUTURE_DATED_AVAILABILITY),
    (lambda: bar(available="2026-01-04T00:00:00+00:00"), Reason.AVAILABLE_BEFORE_EVENT),
    (lambda: {**bar().to_dict(), "available_at": "2026-01-05 10:01"}, Reason.MALFORMED_TIMESTAMP),
    (lambda: {**bar().to_dict(), "symbol": "bad symbol!"}, Reason.INCONSISTENT_IDENTITY),
])
def test_invalid_bars_quarantined(store, record, reason):
    result = MarketArchive(store).ingest([record()], source=SOURCE, now=NOW)
    assert result.rejection_reasons == (reason,) and not store.read(RecordType.BAR)


def test_impossible_ohlc_rejected(store):
    result = MarketArchive(store).ingest([replace(bar(), high=99.), replace(bar(day="2026-01-06"), open=None)],
                                         source=SOURCE, now=NOW)
    assert result.rejection_reasons == (Reason.IMPOSSIBLE_OHLC,) * 2


def test_inconsistent_exchange_identity_rejected(store):
    MarketArchive(store).ingest([bar()], source=SOURCE, now=NOW)
    result = MarketArchive(store).ingest([replace(bar(day="2026-01-06"), exchange="BSE")], source=SOURCE, now=NOW)
    assert result.rejection_reasons == (Reason.INCONSISTENT_IDENTITY,)


# ---- fundamental revisions --------------------------------------------------------------------------------

def filings(store):
    archive = FundamentalArchive(store)
    archive.ingest([revision(), revision(available="2025-06-15T12:00:00+00:00", revenue=125., rid="FY2025-revised",
                                         kind="REVISED")], source="SYNTHETIC_FILINGS", now=NOW)
    return archive


def test_original_filing_selected_before_revision_publication(store):
    selected = filings(store).select_as_of("TEST", "2025-05-20T00:00:00+00:00")
    assert [r.revision_id for r in selected] == ["FY2025-original"]


def test_revised_filing_selected_after_publication_without_rewriting_earlier_replay(store):
    archive = filings(store)
    early = archive.select_as_of("TEST", "2025-05-20T00:00:00+00:00")
    assert archive.select_as_of("TEST", "2025-07-01T00:00:00+00:00")[0].revision_id == "FY2025-revised"
    assert archive.select_as_of("TEST", "2025-05-20T00:00:00+00:00") == early
    history = archive.to_fundamental_history("TEST")
    features = FeatureArchive((), fundamentals=[history])
    assert features.historical_fundamentals("TEST", at("2025-05-20T00:00:00")).annual[0].revenue == 120.
    assert features.historical_fundamentals("TEST", at("2025-07-01T00:00:00")).annual[0].revenue == 125.


def test_future_revision_excluded(store):
    archive = filings(store)
    with pytest.raises(ArchiveError, match=Reason.FUNDAMENTALS_UNAVAILABLE):
        archive.select_as_of("TEST", "2025-04-30T00:00:00+00:00")
    features = FeatureArchive((), fundamentals=[archive.to_fundamental_history("TEST")])
    assert features.historical_fundamentals("TEST", at("2025-04-30T00:00:00")) is None


def test_duplicate_conflicting_revision_rejected(store):
    archive = filings(store)
    result = archive.ingest([
        revision(revenue=999.),
        revision(available="2025-06-15T12:00:00+00:00", revenue=130., rid="FY2025-corrected", kind="CORRECTED"),
        revision(rid="FY2025-second-original", available="2025-08-01T00:00:00+00:00", revenue=1.),
        revision(available="2025-04-30T12:00:00+00:00", rid="FY2025-early-revision", kind="REVISED",
                 published_at="2025-04-30T12:00:00+00:00", revenue=2.),
    ], source="SYNTHETIC_FILINGS", now=NOW)
    assert result.rejection_reasons == (Reason.DUPLICATE_IDENTITY_CONFLICT, Reason.CONFLICTING_REVISION,
                                        Reason.IMPOSSIBLE_REVISION_ORDER, Reason.IMPOSSIBLE_REVISION_ORDER)


def test_current_analysis_cannot_masquerade_as_archived_history(store):
    archive = FundamentalArchive(store)
    result = archive.ingest([FundamentalAnalysis("TEST"), FundamentalHistory("TEST", source="CURRENT"),
                             revision(status=CURRENT, availability_basis="UNVERIFIED")],
                            source="SYNTHETIC_FILINGS", now=NOW)
    assert result.rejection_reasons == (Reason.NOT_ARCHIVE_RECORD,) * 2 and len(result.accepted) == 1
    assert archive.to_fundamental_history("TEST") is None
    with pytest.raises(ArchiveError, match=Reason.FUNDAMENTALS_UNAVAILABLE):
        archive.select_as_of("TEST", NOW)
    assert store.quarantined(RecordType.FUNDAMENTAL)[0]["payload"] == {"type": "FundamentalAnalysis"}


# ---- corporate actions -------------------------------------------------------------------------------------

def test_future_corporate_action_excluded(store):
    ledger = CorporateActionLedger(store)
    ledger.ingest([action()], source="SYNTHETIC_ACTIONS", now=NOW)
    assert ledger.known_as_of("TEST", "2025-05-31T00:00:00+00:00") == ()


def test_corporate_action_availability_respected(store):
    ledger = CorporateActionLedger(store)
    ledger.ingest([action(reconciliation_status="VERIFIED_RECONCILIATION", reconciliation_source="FIXTURE")],
                  source="SYNTHETIC_ACTIONS", now=NOW)
    assert len(ledger.known_as_of("TEST", "2025-06-15T00:00:00+00:00")) == 1
    with pytest.raises(ArchiveError, match=Reason.RECONCILIATION_UNVERIFIED):
        ledger.adjustment_factor("TEST", "2025-05-31T00:00:00+00:00", after="2025-01-01", through="2025-12-31")
    assert ledger.adjustment_factor("TEST", "2025-07-02T00:00:00+00:00", after="2025-01-01", through="2025-12-31") == .5


def test_no_automatic_adjustment_without_verified_reconciliation(store):
    MarketArchive(store).ingest([bar(day="2025-06-30", available="2025-06-30T10:01:00+00:00"),
                                 bar(day="2025-07-01", close=50., available="2025-07-01T10:01:00+00:00")],
                                source=SOURCE, now=NOW)
    before = MarketArchive(store).to_bar_archive("TEST")
    ledger = CorporateActionLedger(store)
    rejected = ledger.ingest([action(action_id="claimed", reconciliation_status="VERIFIED_RECONCILIATION")],
                             source="SYNTHETIC_ACTIONS", now=NOW)
    assert rejected.rejection_reasons == (Reason.RECONCILIATION_UNVERIFIED,)
    ledger.ingest([action()], source="SYNTHETIC_ACTIONS", now=NOW)
    with pytest.raises(ArchiveError, match=Reason.RECONCILIATION_UNVERIFIED):
        ledger.adjustment_factor("TEST", NOW, after="2025-06-30", through="2025-07-01")
    assert MarketArchive(store).to_bar_archive("TEST") == before
    status = archive_status(store, ["TEST"], NOW)["TEST"]
    assert status["corporate_actions"] == Reason.RECONCILIATION_UNVERIFIED


# ---- universe and sector -----------------------------------------------------------------------------------

def test_verified_point_in_time_universe_membership(store):
    archive = UniverseArchive(store)
    archive.ingest([universe(), universe(("AAA", "CCC"), as_of="2025-07-01T00:00:00+00:00",
                                         available="2025-06-25T00:00:00+00:00", version="u2")],
                   source="SYNTHETIC_INDEX", now=NOW)
    assert archive.snapshot_as_of("NIFTY_TEST", "2025-06-28T00:00:00+00:00").symbols == ("AAA", "BBB")
    assert archive.snapshot_as_of("NIFTY_TEST", "2025-07-02T00:00:00+00:00").symbols == ("AAA", "CCC")
    times = (at("2025-03-01T00:00:00"), at("2025-08-01T00:00:00"))
    request = ReplayRequest("pit", (), times, universe_mode=UniverseMode.VERIFIED_POINT_IN_TIME_UNIVERSE,
                            membership=membership_snapshots(store, "NIFTY_TEST", until=max(times)))
    assert universe_at(request, times[0])[0] == ("AAA", "BBB")
    symbols, metadata = universe_at(request, times[1])
    assert symbols == ("AAA", "CCC") and metadata["survivorship_status"] == "VERIFIED_MEMBERSHIP_INCLUDING_DELISTED"


def test_current_universe_cannot_be_backdated(store):
    observed = datetime(2026, 10, 1, tzinfo=timezone.utc)
    current = UniverseSnapshot((UniverseInstrument("AAA", "NSE", "AAA-EQ", "EQ", "EQ", "ANGEL", observed, observed),),
                               "ANGEL_INSTRUMENT_MASTER", "master-v1", observed, observed)
    record = snapshot_from_current_universe("NIFTY_TEST", current)
    assert record.membership_as_of == observed and record.verification_status == CURRENT
    archive = UniverseArchive(store)
    archive.ingest([record], source="ANGEL_INSTRUMENT_MASTER", now=NOW)
    with pytest.raises(ArchiveError, match=Reason.MEMBERSHIP_REQUIRED):
        archive.snapshot_as_of("NIFTY_TEST", NOW)
    assert archive.membership_snapshots("NIFTY_TEST", until=NOW) == ()
    backdated = replace(record, verification_status=VERIFIED, membership_as_of="2020-01-01T00:00:00+00:00",
                        available_at="2020-01-01T00:00:00+00:00", observed_at="2020-01-01T00:00:00+00:00",
                        version="claimed")
    assert reasons(archive.ingest([backdated], source="ANGEL_INSTRUMENT_MASTER", now=NOW)) == {Reason.UNVERIFIABLE_BACKDATED}


def test_survivorship_status_is_explicit(store):
    with pytest.raises(TypeError):
        HistoricalUniverseSnapshot("U", "NSE", "S", "v", ("AAA",), NOW, includes_delisted=False,
                                   verification_status=VERIFIED)
    claimed = replace(universe(delisted=False), survivorship_status=SurvivorshipStatus.SURVIVORSHIP_FREE_VERIFIED)
    current = universe(status=CURRENT, delisted=False, version="u3")
    current = replace(current, survivorship_status=SurvivorshipStatus.DELISTING_COVERAGE_UNVERIFIED)
    result = UniverseArchive(store).ingest([claimed, current, universe(delisted=False, version="u4")],
                                           source="SYNTHETIC_INDEX", now=NOW)
    assert result.rejection_reasons == (Reason.UNVERIFIABLE_BACKDATED,) * 2
    assert result.accepted[0].survivorship_status == SurvivorshipStatus.NOT_SURVIVORSHIP_FREE


def test_current_sector_map_cannot_be_silently_backdated(store):
    observed = datetime(2026, 10, 1, tzinfo=timezone.utc)
    current = SectorClassification("TEST", "IT", "IT", "PROJECT_SECTOR_CONFIG", 100., benchmark="^CNXIT", version="cfg")
    archive = SectorArchive(store)
    archive.ingest([snapshot_from_current_classification(current, observed_at=observed)],
                   source="PROJECT_SECTOR_CONFIG", now=NOW)
    assert archive.feature_payloads(["TEST"], until=NOW) == ()
    with pytest.raises(ArchiveError, match=Reason.SECTOR_UNAVAILABLE):
        archive.classification_as_of("TEST", NOW)
    features = build_feature_archive(store, ["TEST"], sectors_until=NOW)
    assert features.historical_sector("TEST", NOW)["sector_id"] == "UNKNOWN"
    archive.ingest([sector()], source="SYNTHETIC_SECTORS", now=NOW)
    features = build_feature_archive(store, ["TEST"], sectors_until=NOW)
    assert features.historical_sector("TEST", at("2025-01-01T12:00:00"))["sector_id"] == "UNKNOWN"
    assert features.historical_sector("TEST", at("2025-03-01T00:00:00"))["sector_id"] == "IT"


# ---- manifests, versions, storage ---------------------------------------------------------------------------

def test_deterministic_content_version(store, tmp_path):
    other = ArchiveStore(tmp_path / "other")
    first = MarketArchive(store).ingest([bar(), bar(day="2026-01-06")], source=SOURCE, now=NOW)
    second = MarketArchive(other).ingest([bar(day="2026-01-06"), bar()], source=SOURCE, now=NOW)
    assert first.manifest.content_version == second.manifest.content_version
    assert first.manifest.archive_id == second.manifest.archive_id
    assert store._file(RecordType.BAR, "TEST").read_bytes() == other._file(RecordType.BAR, "TEST").read_bytes()
    assert first.manifest.verification_status == "VERIFIED_POINT_IN_TIME"
    assert first.manifest.date_range == ("2026-01-05", "2026-01-06") and first.manifest.symbol_count == 1


def test_retrieval_timestamp_does_not_affect_content_version(store, tmp_path):
    frame = pd.DataFrame({"Open": [10.], "High": [12.], "Low": [9.], "Close": [11.], "Volume": [5.]},
                         index=pd.DatetimeIndex(["2019-01-02"]))
    records = bars_from_current_download("TEST", frame, exchange="NSE", source=SOURCE)
    first = MarketArchive(store).ingest(records, source=SOURCE, now=NOW)
    path = store._file(RecordType.BAR, "TEST")
    before = path.read_bytes()
    second = MarketArchive(store).ingest(records, source=SOURCE, now=NOW + timedelta(days=3))
    assert first.manifest.content_version == second.manifest.content_version
    assert len(second.duplicates) == 1 and not second.accepted and path.read_bytes() == before
    assert replace(records[0], ingested_at=NOW).content_hash == replace(records[0], ingested_at=NOW + timedelta(1)).content_hash
    assert first.manifest.created_at != second.manifest.created_at


def test_material_content_change_changes_version(store, tmp_path):
    first = MarketArchive(store).ingest([bar()], source=SOURCE, now=NOW)
    second = MarketArchive(ArchiveStore(tmp_path / "x")).ingest([bar(close=100.5)], source=SOURCE, now=NOW)
    assert first.manifest.content_version != second.manifest.content_version


@pytest.mark.parametrize("tamper", [
    lambda data: data.replace(b'"close":100.0', b'"close":100.5'),
    lambda data: data[:-5],
    lambda data: data.replace(b"{", b"{ ", 1),
])
def test_corruption_detected(store, tamper):
    result = MarketArchive(store).ingest([bar()], source=SOURCE, now=NOW)
    path = store._file(RecordType.BAR, "TEST")
    path.write_bytes(tamper(path.read_bytes()))
    with pytest.raises(ArchiveCorruptionError):
        store.read(RecordType.BAR)
    with pytest.raises(ArchiveCorruptionError):
        store.verify_fingerprints(json.loads(result.manifest.file_fingerprints_json))


def test_manifest_detects_rewritten_history_but_allows_appends(store):
    result = MarketArchive(store).ingest([bar()], source=SOURCE, now=NOW)
    MarketArchive(store).ingest([bar(day="2026-01-06")], source=SOURCE, now=NOW)
    assert store.verify() == {"bar_version": 2, "fundamental_revision": 0, "corporate_action": 0,
                              "universe_snapshot": 0, "sector_snapshot": 0}
    manifests_path = store.root / "manifests.jsonl"
    manifests_path.write_bytes(manifests_path.read_bytes().replace(b'"accepted_count":1', b'"accepted_count":9', 1))
    with pytest.raises(ArchiveCorruptionError):
        store.manifests()
    assert result.manifest.accepted_count == 1


def test_atomic_writes_leave_existing_archive_intact(store, monkeypatch):
    MarketArchive(store).ingest([bar()], source=SOURCE, now=NOW)
    path = store._file(RecordType.BAR, "TEST")
    before = path.read_bytes()
    def fail(*args):
        raise OSError("disk full")
    monkeypatch.setattr("app.historical_data.store.os.replace", fail)
    with pytest.raises(OSError):
        MarketArchive(store).ingest([bar(day="2026-01-06")], source=SOURCE, now=NOW)
    monkeypatch.undo()
    assert path.read_bytes() == before and len(store.read(RecordType.BAR)) == 1
    assert not list(store.root.rglob("*.jsonl.tmp")) or path.read_bytes() == before


# ---- replay integration ------------------------------------------------------------------------------------

def frame_bars(count=100, trend=.1):
    i = np.arange(count)
    close = 100 + trend * i + np.sin(i / 3)
    return pd.bdate_range("2026-01-01", periods=count), close


def archive_bars(symbol, *, shift=0.):
    index, close = frame_bars()
    records = []
    for day, value in zip(index, close + shift):
        available = (day.tz_localize("Asia/Kolkata") + pd.Timedelta(hours=15, minutes=31)).isoformat()
        records.append(HistoricalBarVersion(symbol, "NSE", SOURCE, "1d", day, value - .1, value + 1, value - 1, value,
            10000., "vendor-v1", VERIFIED, observed_at=available, available_at=available,
            price_basis="SYNTHETIC_COMPARABLE", comparable_prices_verified=True, provenance_json=BASIS))
    return records


def evaluation_time(index=65):
    day = frame_bars()[0][index]
    return (day.tz_localize("Asia/Kolkata") + pd.Timedelta(hours=16)).to_pydatetime()


def populated(root, *, reverse=False):
    store = ArchiveStore(root)
    for symbol in ("TEST", "^NSEI"):
        records = archive_bars(symbol)
        MarketArchive(store).ingest(records[::-1] if reverse else records, source=SOURCE, now=NOW)
    FundamentalArchive(store).ingest([
        revision(available="2024-04-30T00:00:00+00:00", published_at="2024-04-30T00:00:00+00:00", revenue=100.,
                 rid="FY2024-original", period="FY2024", start="2023-04-01", end="2024-03-31"),
        revision(available="2025-04-30T00:00:00+00:00", published_at="2025-04-30T00:00:00+00:00"),
    ], source="SYNTHETIC_FILINGS", now=NOW)
    return store


def request(**changes):
    return ReplayRequest("archive", ("TEST",), (evaluation_time(),), **changes)


def context_for(store):
    req = request()
    return prepare_context(req, "TEST", req.evaluation_times[0], build_feature_archive(store, ["TEST"]))


def test_replay_selects_only_archive_records_eligible_at_t(tmp_path):
    store = populated(tmp_path / "a")
    T = evaluation_time()
    index, _ = frame_bars()
    revised = replace(archive_bars("TEST")[30], close=999., high=1000., version="vendor-v2",
                      observed_at=T + timedelta(days=1), available_at=T + timedelta(days=1))
    MarketArchive(store).ingest([revised], source=SOURCE, now=NOW)
    ctx = context_for(store)
    rows = json.loads(ctx.stock_json)
    assert len(rows) == 66 and all(datetime.fromisoformat(r["available_at"]) <= T for r in rows)
    assert rows[30]["Close"] != 999.
    assert json.loads(ctx.provenance_json)["stock"]["revision_status"] == "VERIFIED_ARCHIVED_VERSIONS"
    assert json.loads(ctx.fundamentals_json)["annual"][-1]["metadata"]["revision_id"] == "FY2025-original"


def test_same_as_of_result_is_deterministic(tmp_path):
    first = replay(context_for(populated(tmp_path / "a")))
    second = replay(context_for(populated(tmp_path / "b", reverse=True)))
    assert first.snapshot is not None, first.failures
    assert first.snapshot.snapshot_id == second.snapshot.snapshot_id


def test_future_archive_records_cannot_leak_into_replay(tmp_path):
    store = populated(tmp_path / "a")
    expected = replay(context_for(store)).snapshot
    T = evaluation_time()
    later = (T + timedelta(days=30)).isoformat()
    future_bars = [replace(r, close=r.close * 3, high=r.high * 3, open=r.open * 3, low=r.low * 3, version="vendor-v9",
                           observed_at=later, available_at=later) for r in archive_bars("TEST")]
    MarketArchive(store).ingest(future_bars, source=SOURCE, now=NOW)
    FundamentalArchive(store).ingest([revision(available=later, published_at="2025-04-30T00:00:00+00:00",
                                               revenue=1e6, rid="FY2025-revised", kind="REVISED")],
                                     source="SYNTHETIC_FILINGS", now=NOW)
    UniverseArchive(store).ingest([universe(("TEST",), as_of=later, available=later)], source="SYNTHETIC_INDEX", now=NOW)
    SectorArchive(store).ingest([sector(available=later)], source="SYNTHETIC_SECTORS", now=NOW)
    CorporateActionLedger(store).ingest([action(available=later, ex=(T + timedelta(days=40)).date().isoformat())],
                                        source="SYNTHETIC_ACTIONS", now=NOW)
    assert replay(context_for(store)).snapshot.snapshot_id == expected.snapshot_id


def test_label_path_remains_separate(tmp_path):
    store = populated(tmp_path / "a")
    features = build_feature_archive(store, ["TEST"])
    assert isinstance(features, FeatureArchive) and not hasattr(features, "load")
    source = Path("app/historical_data/backtesting_adapter.py").read_text(encoding="utf-8")
    assert "OutcomeStore(" not in source and "build_labels" not in source
    run = run_backtest(request(), features, None, output_root=tmp_path / "runs", labels_as_of=NOW)
    assert run.snapshot_count == 1
    labels = [json.loads(l) for l in (Path(run.directory) / "forward_labels.jsonl").read_text().splitlines()]
    assert labels and all(l["status"] == "UNAVAILABLE" and "OUTCOME_ARCHIVE_UNAVAILABLE" in l["reason"] for l in labels)


def test_unverified_market_archive_fails_closed_in_replay(store):
    index, close = frame_bars()
    frame = pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 1.}, index=index)
    for symbol in ("TEST", "^NSEI"):
        MarketArchive(store).ingest(bars_from_current_download(symbol, frame, exchange="NSE", source=SOURCE),
                                    source=SOURCE, now=NOW)
    with pytest.raises(ArchiveError, match=Reason.BARS_UNVERIFIED):
        context_for(store)
    assert archive_status(store, ["TEST"], evaluation_time(), universe_id="NIFTY_TEST") == {
        "TEST": {"bars": Reason.BARS_UNVERIFIED, "fundamentals": Reason.FUNDAMENTALS_UNAVAILABLE,
                 "corporate_actions": "NONE_RECORDED_IN_BAR_RANGE", "sector": Reason.SECTOR_UNAVAILABLE},
        "*universe": Reason.MEMBERSHIP_REQUIRED}


# ---- production policies untouched --------------------------------------------------------------------------

def unchanged(*paths, exclude=()):
    root = Path(__file__).resolve().parents[1]
    names = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", BASELINE, *paths], cwd=root).decode().splitlines()
    names = [n for n in names if n not in exclude]
    assert names
    for name in names:
        old = subprocess.check_output(["git", "show", f"{BASELINE}:{name}"], cwd=root)
        assert (root / name).read_bytes().replace(b"\r\n", b"\n") == old.replace(b"\r\n", b"\n"), name


def test_technical_v2_unchanged():
    unchanged("app/technical_v2")


def test_decision_engine_weights_unchanged():
    unchanged("app/analysis/decision_engine.py", "app/analysis/risk_engine.py")


def test_discovery_weights_unchanged():
    unchanged("app/discovery")


def test_forecast_weights_and_formula_unchanged():
    unchanged("app/forecasting")


def test_valuation_policy_unchanged():
    unchanged("app/valuation")


def test_replay_engine_and_existing_backtesting_unchanged():
    # storage.py/runner.py only gained tagged bar-archive (de)serialization; see the persistence tests below.
    unchanged("app/backtesting", "app/fundamentals", "app/data",
              exclude=("app/backtesting/storage.py", "app/backtesting/runner.py"))


def test_replay_uses_latest_eligible_bar_vintage(tmp_path):
    store = populated(tmp_path / "a")
    original = archive_bars("TEST")[30]
    known = original.available_at + timedelta(days=2)
    corrected = replace(original, close=original.close + .5, high=original.high + .5, version="vendor-v2",
                        observed_at=known, available_at=known)
    MarketArchive(store).ingest([corrected], source=SOURCE, now=NOW)
    rows = json.loads(context_for(store).stock_json)
    assert len(rows) == 66 and rows[30]["Close"] == corrected.close
    assert datetime.fromisoformat(rows[30]["available_at"]) == known


# ---- persisted multi-vintage archives ----------------------------------------------------------------------

def vintaged_store(root):
    """TEST candle 30 gains a correction known before T(65) and another known only after T(65)."""
    store = populated(root)
    original = archive_bars("TEST")[30]
    early = original.available_at + timedelta(days=2)
    late = evaluation_time() + timedelta(days=3)
    MarketArchive(store).ingest([
        replace(original, close=original.close + .5, high=original.high + .5, version="vendor-v2",
                observed_at=early, available_at=early),
        replace(original, close=original.close + .7, high=original.high + .7, version="vendor-v3",
                observed_at=late, available_at=late)], source=SOURCE, now=NOW)
    return store


def run_storage(tmp_path):
    storage = RunStorage(tmp_path, "fixture")
    storage.directory.mkdir(parents=True)
    return storage


def contract(at):
    return BarContract("1d", at, "SESSION_DATE", "STRICT_REPLAY", "NSE")


def test_persisted_multi_vintage_archive_reloads_with_same_latest_eligible_vintage(tmp_path):
    item = MarketArchive(vintaged_store(tmp_path / "a")).to_bar_archive("TEST")
    storage = run_storage(tmp_path)
    path = storage.cache_archive(item)
    restored = load_bar_archive(path)
    assert type(restored) is VintagedBarArchive and restored == item
    assert path.name == restored.content_hash + ".json.gz" and storage.cache_archive(item) == path
    original = archive_bars("TEST")[30].close
    for index, expected in ((65, original + .5), (80, original + .7)):
        frame = restored.as_of(contract(evaluation_time(index)))
        pd.testing.assert_frame_equal(frame, item.as_of(contract(evaluation_time(index))))
        assert frame.iloc[30]["Close"] == expected


def test_reloaded_archive_keeps_earlier_replay_unchanged_by_later_vintage(tmp_path):
    store = populated(tmp_path / "a")
    original = archive_bars("TEST")[30]
    early = original.available_at + timedelta(days=2)
    MarketArchive(store).ingest([replace(original, close=original.close + .5, high=original.high + .5,
        version="vendor-v2", observed_at=early, available_at=early)], source=SOURCE, now=NOW)
    expected = replay(context_for(store)).snapshot
    late = evaluation_time() + timedelta(days=3)
    MarketArchive(store).ingest([replace(original, close=original.close + .7, high=original.high + .7,
        version="vendor-v3", observed_at=late, available_at=late)], source=SOURCE, now=NOW)
    reloaded = load_feature_bundle(json.loads(canonical(feature_bundle(store, ["TEST"]))))
    assert type(reloaded.bars("TEST")) is VintagedBarArchive
    req = request()
    assert replay(prepare_context(req, "TEST", req.evaluation_times[0], reloaded)).snapshot == expected
    cached = load_bar_archive(run_storage(tmp_path).cache_archive(reloaded.bars("TEST")))
    pd.testing.assert_frame_equal(cached.as_of(contract(evaluation_time())),
                                  reloaded.bars("TEST").as_of(contract(evaluation_time())))


def test_legacy_plain_bar_archive_payloads_load_unchanged(tmp_path):
    index, close = frame_bars()
    frame = pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1, "Close": close, "Volume": 1.}, index=index)
    item = BarArchive.from_frame("TEST", frame, source=SOURCE, version="legacy")
    legacy = asdict(item)
    assert bar_archive_payload(item) == legacy and item.content_hash == digest(legacy)
    assert type(bar_archive_from_payload(legacy)) is BarArchive and bar_archive_from_payload(legacy) == item
    path = run_storage(tmp_path).cache_archive(item)
    assert json.loads(gzip.decompress(path.read_bytes())) == legacy and path.name == digest(legacy) + ".json.gz"
    assert type(load_bar_archive(path)) is BarArchive and load_bar_archive(path) == item
    assert type(load_feature_bundle({"bars": [legacy]}).bars("TEST")) is BarArchive


@pytest.mark.parametrize("tamper", ["strip_kind", "rows", "unknown_kind"])
def test_persisted_bar_archive_corruption_fails_closed(tmp_path, tamper):
    item = MarketArchive(vintaged_store(tmp_path / "a")).to_bar_archive("TEST")
    storage = run_storage(tmp_path)
    path = storage.cache_archive(item)
    raw = json.loads(gzip.decompress(path.read_bytes()))
    if tamper == "strip_kind":
        raw.pop("archive_kind")
    elif tamper == "rows":
        rows = json.loads(raw["rows_json"])
        rows[30]["Close"] += 1
        raw["rows_json"] = canonical(rows)
    else:
        raw["archive_kind"] = "app.evil"
    path.write_bytes(gzip.compress(canonical(raw).encode("utf-8"), mtime=0))
    with pytest.raises(ValueError, match="Archive checksum mismatch|Unknown bar archive kind"):
        load_bar_archive(path)
    with pytest.raises(ValueError, match="Corrupted immutable bar cache"):
        storage.cache_archive(item)


def test_cli_replays_persisted_multi_vintage_feature_bundle(tmp_path, monkeypatch, capsys):
    store = vintaged_store(tmp_path / "a")
    times = (evaluation_time(), evaluation_time(80))
    bundle = tmp_path / "features.json"
    bundle.write_text(canonical(feature_bundle(store, ["TEST"])), encoding="utf-8")
    request_file = tmp_path / "request.json"
    request_file.write_text(canonical({"run_id": "cli", "symbols": ["TEST"], "evaluation_times": times}), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["runner", "--request", str(request_file), "--features", str(bundle),
                                      "--output-root", str(tmp_path / "cli"), "--labels-as-of", NOW.isoformat()])
    runner.main()
    out = json.loads(capsys.readouterr().out)
    expected = run_backtest(ReplayRequest("cli", ("TEST",), times), build_feature_archive(store, ["TEST"]), None,
                            output_root=tmp_path / "memory", labels_as_of=NOW)
    assert out["snapshots"] == expected.snapshot_count == 2 and out["failures"] == expected.failure_count

    def snapshot_ids(directory):
        lines = (Path(directory) / "replay_snapshots.jsonl").read_text(encoding="utf-8").splitlines()
        return sorted(json.loads(line)["snapshot_id"] for line in lines)
    assert snapshot_ids(out["directory"]) == snapshot_ids(expected.directory)
    cached = [load_bar_archive(p) for p in (Path(out["directory"]) / "bar_cache").glob("*.json.gz")]
    assert sorted(type(a).__name__ for a in cached) == ["VintagedBarArchive", "VintagedBarArchive"]


def test_untagged_reload_of_vintage_rows_selects_the_same_bars(tmp_path):
    """Technical V2 already keeps the latest eligible revision per candle, so even
    an untagged reload must agree with VintagedBarArchive at every T."""
    item = MarketArchive(vintaged_store(tmp_path / "a")).to_bar_archive("TEST")
    untagged = BarArchive(**asdict(item))
    for index in (40, 65, 80):
        pd.testing.assert_frame_equal(untagged.as_of(contract(evaluation_time(index))),
                                      item.as_of(contract(evaluation_time(index))))


def test_reloaded_vintages_follow_availability_dates_and_stay_deterministic(tmp_path):
    """Vintage A (available 2025-05-01) and B (2025-06-15) of one candle survive persistence unflattened."""
    store, storage = ArchiveStore(tmp_path / "a"), run_storage(tmp_path)
    index = pd.bdate_range("2025-01-01", "2025-04-30")
    records = []
    for i, day in enumerate(index):
        value = 100. + i
        available = (day.tz_localize("Asia/Kolkata") + pd.Timedelta(hours=15, minutes=31)).isoformat()
        records.append(HistoricalBarVersion("TEST", "NSE", SOURCE, "1d", day, value - .1, value + 1, value - 1, value,
            10000., "vendor-v1", VERIFIED, observed_at=available, available_at=available,
            price_basis="SYNTHETIC_COMPARABLE", comparable_prices_verified=True, provenance_json=BASIS))
    base = records[-10]

    def vintage(name, delta, known):
        return replace(base, close=base.close + delta, high=base.high + delta, version=name,
                       observed_at=known, available_at=known)
    market = MarketArchive(store)
    market.ingest(records + [vintage("vendor-A", .5, "2025-05-01T10:00:00+00:00")], source=SOURCE, now=NOW)
    before_b = load_bar_archive(storage.cache_archive(market.to_bar_archive("TEST")))
    market.ingest([vintage("vendor-B", .9, "2025-06-15T10:00:00+00:00")], source=SOURCE, now=NOW)
    item = market.to_bar_archive("TEST")
    first, second = load_bar_archive(storage.cache_archive(item)), load_bar_archive(storage.cache_archive(item))
    bundled = load_feature_bundle(json.loads(canonical(feature_bundle(store, ["TEST"], benchmarks=())))).bars("TEST")
    assert all(type(a) is VintagedBarArchive for a in (before_b, first, second, bundled))
    assert len(json.loads(first.rows_json)) == len(index) + 2
    for when, close in (("2025-04-30T12:00:00+00:00", base.close), ("2025-05-20T12:00:00+00:00", base.close + .5),
                        ("2025-06-14T12:00:00+00:00", base.close + .5), ("2025-07-01T12:00:00+00:00", base.close + .9)):
        frames = [a.as_of(contract(at(when))) for a in (item, first, second, bundled)]
        for frame in frames[1:]:
            pd.testing.assert_frame_equal(frame, frames[0])
        assert len(frames[0]) == len(index) and frames[0].iloc[-10]["Close"] == close
        assert (frames[0]["available_at"].map(pd.Timestamp) <= pd.Timestamp(at(when))).all()
        if when < "2025-06-15":
            pd.testing.assert_frame_equal(before_b.as_of(contract(at(when))), frames[0])
