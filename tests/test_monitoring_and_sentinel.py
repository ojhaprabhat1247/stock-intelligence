"""Unit tests for intraday market state tracker, position sentinel, and emergency interceptor."""
from datetime import datetime, date, time
import pytest
import zoneinfo

from app.daily_pipeline.scheduler import IST
from app.execution.paper_broker import PaperBroker
from app.monitoring.interceptor import EmergencyOrderInterceptor
from app.monitoring.market_state import MarketSessionState, MarketStateTracker
from app.monitoring.sentinel import PositionSentinel, TriggerType
from app.simulation.portfolio import Portfolio


@pytest.fixture(autouse=True)
def calendar_mock(monkeypatch):
    """NSE trading days are Monday-Friday in tests."""
    monkeypatch.setattr("app.data.calendar_service.is_trading_day", lambda d, e: d.weekday() < 5)


def test_market_state_tracker_phases():
    tracker = MarketStateTracker(exchange="NSE")

    # Regular trading Wednesday: 2026-10-21
    # 1. 09:05 IST -> PRE_OPEN
    t_pre = datetime(2026, 10, 21, 9, 5, tzinfo=IST)
    assert tracker.get_state(t_pre) == MarketSessionState.PRE_OPEN
    assert tracker.is_live_trading_active(t_pre) is False

    # 2. 11:30 IST -> REGULAR_MARKET_OPEN
    t_open = datetime(2026, 10, 21, 11, 30, tzinfo=IST)
    assert tracker.get_state(t_open) == MarketSessionState.REGULAR_MARKET_OPEN
    assert tracker.is_live_trading_active(t_open) is True

    # 3. 15:35 IST -> POST_MARKET
    t_post = datetime(2026, 10, 21, 15, 35, tzinfo=IST)
    assert tracker.get_state(t_post) == MarketSessionState.POST_MARKET
    assert tracker.is_live_trading_active(t_post) is False

    # 4. 16:00 IST -> POST_MARKET_SETTLEMENT
    t_settle = datetime(2026, 10, 21, 16, 0, tzinfo=IST)
    assert tracker.get_state(t_settle) == MarketSessionState.POST_MARKET_SETTLEMENT

    # 5. Sunday 11:00 IST -> CLOSED
    t_sun = datetime(2026, 10, 25, 11, 0, tzinfo=IST)
    assert tracker.get_state(t_sun) == MarketSessionState.CLOSED


def test_sentinel_stop_loss_trigger():
    portfolio = Portfolio(initial_capital=500_000.0)
    # Buy 100 shares @ 1000, stop-loss 970 (3% stop)
    portfolio.open_position(
        symbol="INFY",
        quantity=100,
        entry_price=1000.0,
        entry_time=datetime(2026, 10, 21, 9, 30, tzinfo=IST),
        entry_costs=50.0,
        stop_loss_price=970.0,
        take_profit_price=1060.0,
    )

    sentinel = PositionSentinel(enable_trailing_stop=False)

    # Price drops to 965 (below 970 stop-loss)
    report = sentinel.evaluate(portfolio, live_prices={"INFY": 965.0})
    assert len(report.triggers) == 1
    trig = report.triggers[0]
    assert trig.symbol == "INFY"
    assert trig.trigger_type == TriggerType.STOP_LOSS
    assert trig.trigger_price == 970.0
    assert trig.current_price == 965.0


def test_sentinel_take_profit_trigger():
    portfolio = Portfolio(initial_capital=500_000.0)
    portfolio.open_position(
        symbol="TCS",
        quantity=50,
        entry_price=3000.0,
        entry_time=datetime(2026, 10, 21, 9, 30, tzinfo=IST),
        entry_costs=50.0,
        stop_loss_price=2910.0,
        take_profit_price=3180.0,  # 6% target
    )

    sentinel = PositionSentinel(enable_trailing_stop=False)

    # Price rallies to 3200 (above 3180 take-profit)
    report = sentinel.evaluate(portfolio, live_prices={"TCS": 3200.0})
    assert len(report.triggers) == 1
    trig = report.triggers[0]
    assert trig.symbol == "TCS"
    assert trig.trigger_type == TriggerType.TAKE_PROFIT
    assert trig.trigger_price == 3180.0


def test_sentinel_trailing_stop_dynamic_ratchet():
    portfolio = Portfolio(initial_capital=500_000.0)
    # Buy 100 shares @ 1000, initial SL = 970, trailing stop = 3%
    pos = portfolio.open_position(
        symbol="RELIANCE",
        quantity=100,
        entry_price=1000.0,
        entry_time=datetime(2026, 10, 21, 9, 30, tzinfo=IST),
        entry_costs=50.0,
        stop_loss_price=970.0,
        take_profit_price=1200.0,
    )

    sentinel = PositionSentinel(enable_trailing_stop=True, trailing_stop_pct=0.03)

    # Price rises to 1100 (new peak)
    rep1 = sentinel.evaluate(portfolio, live_prices={"RELIANCE": 1100.0})
    assert len(rep1.triggers) == 0
    assert len(rep1.trailing_stops_updated) == 1

    # New trailing stop should be 1100 * (1 - 0.03) = 1067.0
    assert abs(pos.stop_loss_price - 1067.0) < 1e-4

    # Now price drops to 1065 (below 1067 trailing stop)
    rep2 = sentinel.evaluate(portfolio, live_prices={"RELIANCE": 1065.0})
    assert len(rep2.triggers) == 1
    trig = rep2.triggers[0]
    assert trig.trigger_type == TriggerType.TRAILING_STOP
    assert trig.unrealized_pnl_pct > 0  # Still locks in profit!


def test_emergency_order_interceptor_executes_exit(tmp_path):
    broker = PaperBroker(
        portfolio=Portfolio(initial_capital=500_000.0),
        storage_dir=tmp_path / "broker",
    )

    # Open position
    broker.portfolio.open_position(
        symbol="INFY",
        quantity=100,
        entry_price=1500.0,
        entry_time=datetime(2026, 10, 21, 9, 30, tzinfo=IST),
        entry_costs=50.0,
        stop_loss_price=1455.0,
    )

    interceptor = EmergencyOrderInterceptor(paper_broker=broker)
    sentinel = PositionSentinel()

    # Trigger fired @ 1450
    report = sentinel.evaluate(broker.portfolio, live_prices={"INFY": 1450.0})
    assert len(report.triggers) == 1

    executed = interceptor.intercept_and_execute(report.triggers, session_date="2026-10-21")
    # Verified: position was closed and order was executed
    assert len(executed) >= 1
    assert "INFY" not in broker.portfolio.positions
    assert len(broker.portfolio.closed_trades) == 1
    trade = broker.portfolio.closed_trades[0]
    assert trade.symbol == "INFY"
