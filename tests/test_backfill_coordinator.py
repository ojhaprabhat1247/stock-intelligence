"""Tests for HistoricalBackfillCoordinator and Offline Ingestion."""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from app.backtesting.models import canonical, utc
from app.historical_data.backfill_coordinator import (
    BackfillPlan,
    BackfillResult,
    HistoricalBackfillCoordinator,
    MockBackfillProvider,
    OfflineDumpBackfillProvider,
    main as cli_main,
)
from app.historical_data.market_archive import MarketArchive
from app.historical_data.models import HistoricalBarVersion, VerificationStatus
from app.historical_data.store import ArchiveStore


@pytest.fixture(autouse=True)
def calendar_mock(monkeypatch):
    """NSE trading days are Monday-Friday in tests."""
    monkeypatch.setattr("app.data.calendar_service.is_trading_day", lambda d, e: d.weekday() < 5)


BASIS = {"verification_basis": "TEST_BACKFILL"}


def make_test_bar(symbol: str, day: str, close: float, source: str = "ANGEL_ONE") -> HistoricalBarVersion:
    avail = f"{day}T10:01:00+00:00"
    return HistoricalBarVersion(
        symbol=symbol,
        exchange="NSE",
        source=source,
        interval="1d",
        event_time=day,
        open=close - 0.5,
        high=close + 1.0,
        low=close - 1.0,
        close=close,
        volume=50000.0,
        version=f"cap:{source}:{day}:r1",
        verification_status=VerificationStatus.VERIFIED_POINT_IN_TIME,
        observed_at=avail,
        available_at=avail,
        price_basis="ANGEL_ONE_DAILY_AS_PUBLISHED",
        comparable_prices_verified=True,
        provenance_json=BASIS,
        source_record_id=f"{symbol}:{day}",
    )


def test_backfill_plan_identifies_exact_missing_sessions(tmp_path):
    store = ArchiveStore(tmp_path / "archive")
    market = MarketArchive(store)

    # Ingest exactly 5 bars mimicking the real archive:
    # 2026-10-06 (Tue), 2026-10-07 (Wed), 2026-10-14 (Wed), 2026-10-15 (Thu), 2026-10-30 (Fri)
    bars = [
        make_test_bar("INFY", "2026-10-06", 1500.0),
        make_test_bar("INFY", "2026-10-07", 1510.0),
        make_test_bar("INFY", "2026-10-14", 1520.0),
        make_test_bar("INFY", "2026-10-15", 1530.0),
        make_test_bar("INFY", "2026-10-30", 1550.0),
    ]
    market.ingest(bars, source="ANGEL_ONE", now=datetime(2026, 12, 1, tzinfo=timezone.utc))

    coordinator = HistoricalBackfillCoordinator(store)
    plan = coordinator.plan_symbol("INFY", from_date="2026-10-06", to_date="2026-10-30")

    assert plan.symbol == "INFY"
    # From Oct 6 to Oct 30: 19 weekdays (trading sessions)
    assert plan.captured_count == 5
    assert plan.missing_count == plan.expected_trading_days - 5
    assert plan.lookback_ready is False  # 5 bars < 6
    assert plan.short_term_mature is False  # 5 bars < 26
    assert "2026-10-08" in plan.missing_sessions
    assert "2026-10-09" in plan.missing_sessions
    assert "2026-10-06" not in plan.missing_sessions


def test_backfill_execution_closes_all_gaps(tmp_path):
    store = ArchiveStore(tmp_path / "archive")
    market = MarketArchive(store)

    # Ingest 5 initial bars
    bars = [
        make_test_bar("INFY", "2026-10-06", 1500.0),
        make_test_bar("INFY", "2026-10-07", 1510.0),
        make_test_bar("INFY", "2026-10-14", 1520.0),
        make_test_bar("INFY", "2026-10-15", 1530.0),
        make_test_bar("INFY", "2026-10-30", 1550.0),
    ]
    market.ingest(bars, source="ANGEL_ONE", now=datetime(2026, 12, 1, tzinfo=timezone.utc))

    provider = MockBackfillProvider(name="ANGEL_ONE")
    coordinator = HistoricalBackfillCoordinator(store, provider=provider)

    results = coordinator.execute(
        ["INFY"],
        from_date="2026-10-06",
        to_date="2026-10-30",
        now=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )

    assert len(results) == 1
    res = results[0]
    assert res.missing_before > 0
    assert res.bars_ingested == res.missing_before
    assert res.missing_after == 0
    assert res.session_continuity == "CONTINUOUS_NO_GAPS"
    assert res.technical_lookback_ready is True
    assert res.status == "SUCCESS_GAPS_CLOSED"


def test_backfill_rejects_impossible_ohlc_bars(tmp_path):
    store = ArchiveStore(tmp_path / "archive")
    market = MarketArchive(store)
    market.ingest([make_test_bar("TCS", "2026-10-06", 3000.0)], source="ANGEL_ONE", now=datetime(2026, 12, 1, tzinfo=timezone.utc))

    class BadOhlcProvider:
        name = "ANGEL_ONE"

        def fetch_bars(self, symbol, dates, exchange="NSE"):
            bars = []
            for d in dates:
                avail = f"{d}T10:01:00+00:00"
                # Corrupt: low (3500) > high (3200)
                bars.append(
                    HistoricalBarVersion(
                        symbol=symbol,
                        exchange=exchange,
                        source=self.name,
                        interval="1d",
                        event_time=d,
                        open=3100.0,
                        high=3200.0,
                        low=3500.0,  # Impossible!
                        close=3150.0,
                        volume=1000.0,
                        version=f"backfill:{self.name}:{d}:r1",
                        verification_status=VerificationStatus.VERIFIED_POINT_IN_TIME,
                        observed_at=avail,
                        available_at=avail,
                        price_basis="VERIFIED_HISTORICAL_DAILY",
                        comparable_prices_verified=True,
                    )
                )
            return bars

    coordinator = HistoricalBackfillCoordinator(store, provider=BadOhlcProvider())
    results = coordinator.execute(["TCS"], from_date="2026-10-06", to_date="2026-10-08", now=datetime(2026, 12, 1, tzinfo=timezone.utc))

    assert len(results) == 1
    res = results[0]
    assert res.bars_rejected > 0
    assert res.bars_ingested == 0
    assert res.status == "FAILED"


def test_backfill_offline_dump_provider(tmp_path):
    archive_dir = tmp_path / "archive"
    dump_dir = tmp_path / "dump"
    dump_dir.mkdir(parents=True)

    store = ArchiveStore(archive_dir)
    market = MarketArchive(store)
    market.ingest([make_test_bar("RELIANCE", "2026-10-06", 2500.0, source="OFFLINE_DUMP")], source="OFFLINE_DUMP", now=datetime(2026, 12, 1, tzinfo=timezone.utc))

    # Write dump file for RELIANCE
    dump_file = dump_dir / "RELIANCE.jsonl"
    rows = [
        {"event_time": "2026-10-07", "open": 2505.0, "high": 2520.0, "low": 2490.0, "close": 2515.0, "volume": 120000.0},
        {"event_time": "2026-10-08", "open": 2515.0, "high": 2530.0, "low": 2500.0, "close": 2525.0, "volume": 110000.0},
    ]
    with dump_file.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")

    provider = OfflineDumpBackfillProvider(dump_dir, name="OFFLINE_DUMP")
    coordinator = HistoricalBackfillCoordinator(store, provider=provider)

    results = coordinator.execute(["RELIANCE"], from_date="2026-10-06", to_date="2026-10-08", now=datetime(2026, 12, 1, tzinfo=timezone.utc))

    assert len(results) == 1
    res = results[0]
    assert res.bars_ingested == 2
    assert res.missing_after == 0
    assert res.session_continuity == "CONTINUOUS_NO_GAPS"


def test_backfill_reaches_short_term_maturity(tmp_path):
    store = ArchiveStore(tmp_path / "archive")
    provider = MockBackfillProvider(name="ANGEL_ONE")
    coordinator = HistoricalBackfillCoordinator(store, provider=provider)

    # Span of 35 trading days (7 weeks): Jan 5 to Feb 20, 2026
    results = coordinator.execute(
        ["INFY"],
        from_date="2026-01-05",
        to_date="2026-02-20",
        now=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )

    assert len(results) == 1
    res = results[0]
    assert res.missing_after == 0
    assert res.technical_lookback_ready is True
    assert res.short_term_mature is True  # >= 26 bars
    assert res.session_continuity == "CONTINUOUS_NO_GAPS"


def test_backfill_cli_plan_and_dry_run(tmp_path):
    archive_dir = tmp_path / "archive"
    store = ArchiveStore(archive_dir)
    market = MarketArchive(store)
    market.ingest([make_test_bar("INFY", "2026-10-06", 1500.0)], source="ANGEL_ONE", now=datetime(2026, 12, 1, tzinfo=timezone.utc))

    # Dry run plan
    code = cli_main([
        "--archive", str(archive_dir),
        "--symbols", "INFY",
        "--from-date", "2026-10-06",
        "--to-date", "2026-10-10",
        "--dry-run",
    ])
    assert code == 0
