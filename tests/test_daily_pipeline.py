"""Unit and integration tests for the daily operational pipeline, scheduler, and morning order staging."""
from datetime import datetime, date, time, timedelta, timezone
import json
from pathlib import Path
import pytest
import zoneinfo

from app.daily_pipeline.briefing import DailyExecutiveDigest, StagedOrder
from app.daily_pipeline.cli import run_daily_pipeline_cli
from app.daily_pipeline.orchestrator import (
    DailyPipelineConfig,
    DailyPipelineOrchestrator,
    DailyPipelineRunResult,
)
from app.daily_pipeline.scheduler import ExchangeScheduleManager, IST
from app.historical_data.backfill_coordinator import MockBackfillProvider
from app.historical_data.market_archive import MarketArchive
from app.historical_data.models import HistoricalBarVersion, VerificationStatus
from app.historical_data.store import ArchiveStore
from app.simulation.strategy import StrategyPolicy


@pytest.fixture(autouse=True)
def calendar_mock(monkeypatch):
    """NSE trading days are Monday-Friday in tests."""
    monkeypatch.setattr("app.data.calendar_service.is_trading_day", lambda d, e: d.weekday() < 5)


def test_scheduler_exchange_sessions_and_settlement_timing():
    scheduler = ExchangeScheduleManager(exchange="NSE")

    # Regular Wednesday: 2026-10-21
    wed = date(2026, 10, 21)
    assert scheduler.is_trading_day(wed) is True

    # Regular Saturday: 2026-10-24
    sat = date(2026, 10, 24)
    assert scheduler.is_trading_day(sat) is False

    # Previous session before Monday 2026-10-26 must be Friday 2026-10-23
    mon = date(2026, 10, 26)
    assert scheduler.get_previous_session(mon) == date(2026, 10, 23)

    # Next session after Friday 2026-10-23 must be Monday 2026-10-26
    fri = date(2026, 10, 23)
    assert scheduler.get_next_session(fri) == date(2026, 10, 26)

    # Settlement window checks
    # Wednesday 14:00 IST -> Market still open, settlement window NOT open
    noon_wed = datetime(2026, 10, 21, 14, 0, tzinfo=IST)
    assert scheduler.is_settlement_window_open(noon_wed) is False

    # Wednesday 16:00 IST -> Post-market, settlement window IS open
    post_wed = datetime(2026, 10, 21, 16, 0, tzinfo=IST)
    assert scheduler.is_settlement_window_open(post_wed) is True

    # Weekend Saturday 10:00 IST -> Settlement window IS open (previous session settled)
    weekend = datetime(2026, 10, 24, 10, 0, tzinfo=IST)
    assert scheduler.is_settlement_window_open(weekend) is True


BASIS = {"verification_basis": "TEST_PIPELINE"}


def _make_bar(symbol: str, session: date, close: float = 1000.0) -> HistoricalBarVersion:
    day = str(session)
    avail = f"{day}T10:01:00+00:00"
    return HistoricalBarVersion(
        symbol=symbol,
        exchange="NSE",
        source="ANGEL_ONE",
        interval="1d",
        event_time=day,
        open=close - 5.0,
        high=close + 10.0,
        low=close - 10.0,
        close=close,
        volume=100_000.0,
        version=f"cap:ANGEL_ONE:{day}:r1",
        verification_status=VerificationStatus.VERIFIED_POINT_IN_TIME,
        observed_at=avail,
        available_at=avail,
        price_basis="ANGEL_ONE_DAILY_AS_PUBLISHED",
        comparable_prices_verified=True,
        provenance_json=BASIS,
    )


def test_orchestrator_clean_run_with_synthetic_archive(tmp_path):
    store = ArchiveStore(tmp_path)
    market = MarketArchive(store)

    # Ingest 7 continuous trading sessions for INFY and ^NSEI
    sessions = [
        date(2026, 10, 20),
        date(2026, 10, 21),
        date(2026, 10, 22),
        date(2026, 10, 23),
        date(2026, 10, 26),
        date(2026, 10, 27),
        date(2026, 10, 28),
    ]

    bars = []
    for s in sessions:
        bars.append(_make_bar("INFY", s, close=1500.0))
        bars.append(_make_bar("^NSEI", s, close=24000.0))

    market.ingest(bars, source="ANGEL_ONE", now=datetime(2026, 10, 28, 16, 0, tzinfo=timezone.utc))

    config = DailyPipelineConfig(
        archive_root=tmp_path,
        symbols=["INFY"],
        benchmark_symbol="^NSEI",
        as_of=datetime(2026, 10, 28, 16, 0, tzinfo=timezone.utc),
        auto_backfill=False,
    )

    orchestrator = DailyPipelineOrchestrator(config)
    result = orchestrator.run()

    assert result.status == "SUCCESS"
    assert result.archive_status == "CONTINUOUS_NO_GAPS"
    assert result.gaps_healed_count == 0
    assert result.session_date == "2026-10-28"
    assert result.next_session_date == "2026-10-29"


def test_orchestrator_auto_healing_triggers_on_gaps(tmp_path):
    store = ArchiveStore(tmp_path)
    market = MarketArchive(store)

    # Ingest day 1 and day 5 (intentional gap of days 2, 3, 4)
    day1 = date(2026, 10, 20)
    day5 = date(2026, 10, 26)

    bars = [
        _make_bar("TCS", day1, close=3500.0),
        _make_bar("TCS", day5, close=3600.0),
        _make_bar("^NSEI", day1, close=24000.0),
        _make_bar("^NSEI", day5, close=24500.0),
    ]
    market.ingest(bars, source="ANGEL_ONE", now=datetime(2026, 10, 26, 16, 0, tzinfo=timezone.utc))

    config = DailyPipelineConfig(
        archive_root=tmp_path,
        symbols=["TCS"],
        benchmark_symbol="^NSEI",
        as_of=datetime(2026, 10, 26, 16, 0, tzinfo=timezone.utc),
        auto_backfill=True,
        backfill_provider=MockBackfillProvider(),
    )

    orchestrator = DailyPipelineOrchestrator(config)
    result = orchestrator.run()

    # Gap between 10-20 and 10-26 should be identified and auto-healed
    assert result.archive_status == "AUTO_HEALED"
    assert result.gaps_healed_count == 3  # 3 missing trading sessions: 10-21, 10-22, 10-23
    assert result.status == "SUCCESS"


def test_orchestrator_high_conviction_buy_stages_morning_order(tmp_path):
    store = ArchiveStore(tmp_path)
    market = MarketArchive(store)

    # Ingest baseline bars
    for s in [date(2026, 10, 20), date(2026, 10, 21), date(2026, 10, 22), date(2026, 10, 23), date(2026, 10, 26), date(2026, 10, 27)]:
        market.ingest([_make_bar("RELIANCE", s, close=2500.0)], source="ANGEL_ONE", now=datetime(2026, 10, 27, 16, 0, tzinfo=timezone.utc))

    # Override predictions with high conviction BUY
    preds = {
        "2026-10-27": {
            "RELIANCE": {"p_up": 0.75, "p_down": 0.10}
        }
    }

    config = DailyPipelineConfig(
        archive_root=tmp_path,
        symbols=["RELIANCE"],
        as_of=datetime(2026, 10, 27, 16, 0, tzinfo=timezone.utc),
        auto_backfill=False,
        predictions_override=preds,
        initial_capital=1_000_000.0,
    )

    orchestrator = DailyPipelineOrchestrator(config)
    result = orchestrator.run()

    assert result.signals_count["BUY"] == 1
    assert len(result.staged_orders) == 1

    order = result.staged_orders[0]
    assert order.symbol == "RELIANCE"
    assert order.action == "BUY"
    assert order.order_type == "MOO"
    assert order.quantity > 0
    assert order.stop_loss_price is not None
    assert order.take_profit_price is not None
    assert order.stop_loss_price < order.estimated_price < order.take_profit_price


def test_daily_executive_digest_formatting():
    order = StagedOrder(
        symbol="INFY",
        action="BUY",
        order_type="MOO",
        quantity=50,
        estimated_price=1500.0,
        estimated_cost=75050.0,
        stop_loss_price=1455.0,
        take_profit_price=1590.0,
        conviction=0.65,
        target_sessions=5,
    )

    digest = DailyExecutiveDigest(
        session_date="2026-10-27",
        generated_at="2026-10-27 16:30:00 IST",
        next_session_date="2026-10-28",
        archive_status="CONTINUOUS_NO_GAPS",
        gaps_healed_count=0,
        benchmark_symbol="^NSEI",
        benchmark_close=24200.0,
        benchmark_change_pct=0.45,
        total_symbols_evaluated=1,
        signals_summary={"BUY": 1, "SELL": 0, "HOLD": 0},
        top_conviction_picks=[{"symbol": "INFY", "action": "BUY", "conviction": 0.65, "p_up": 0.75, "p_down": 0.10, "horizon": 5}],
        staged_orders=[order],
        portfolio_equity=1_000_000.0,
        portfolio_cash=924_950.0,
        portfolio_daily_pnl=5_000.0,
        portfolio_drawdown_pct=0.25,
        active_positions_count=1,
    )

    md = digest.to_markdown()
    assert "# Daily Executive Intelligence Briefing: 2026-10-27" in md
    assert "Target Execution Session: `2026-10-28`" in md
    assert "INFY" in md
    assert "MOO" in md

    ascii_rep = digest.to_ascii()
    assert "DAILY EXECUTIVE INTELLIGENCE BRIEFING" in ascii_rep
    assert "INFY" in ascii_rep

    d = digest.to_dict()
    assert d["session_date"] == "2026-10-27"
    assert len(d["staged_orders"]) == 1
    assert json.dumps(d)  # JSON serialization without error


def test_daily_pipeline_cli_dry_run_and_schedule_flags(tmp_path):
    # Test --check-schedule
    code_sched = run_daily_pipeline_cli(["--check-schedule"])
    assert code_sched == 0

    # Test full pipeline with exports
    out_md = tmp_path / "briefing.md"
    out_json = tmp_path / "briefing.json"

    args = [
        "--archive", "storage/historical_archive",
        "--symbols", "INFY,RELIANCE",
        "--dry-run",
        "--export-markdown", str(out_md),
        "--export-json", str(out_json),
    ]

    code_run = run_daily_pipeline_cli(args)
    assert code_run == 0
    assert out_md.exists()
    assert out_json.exists()
