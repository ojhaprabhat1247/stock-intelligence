"""Unit tests for the autonomous trading supervisor and multi-phase engine."""
from datetime import datetime, date, time
import pytest
import zoneinfo

from app.daily_pipeline.briefing import StagedOrder
from app.daily_pipeline.scheduler import IST
from app.execution.angel_gateway import AngelOneExecutionGateway
from app.execution.paper_broker import PaperBroker
from app.execution.models import OrderStatus
from app.simulation.portfolio import Portfolio
from app.supervisor.cli import run_supervisor_cli
from app.supervisor.engine import AutonomousSupervisor
from app.supervisor.state import SupervisorPhase


@pytest.fixture(autouse=True)
def calendar_mock(monkeypatch):
    """NSE trading days are Monday-Friday in tests."""
    monkeypatch.setattr("app.data.calendar_service.is_trading_day", lambda d, e: d.weekday() < 5)


def test_supervisor_phase_transitions():
    supervisor = AutonomousSupervisor()
    wed = date(2026, 10, 28)

    # 08:30 -> OFF_MARKET_IDLE
    assert supervisor.determine_phase(datetime.combine(wed, time(8, 30), tzinfo=IST)) == SupervisorPhase.OFF_MARKET_IDLE

    # 09:05 -> PRE_MARKET_STAGING
    assert supervisor.determine_phase(datetime.combine(wed, time(9, 5), tzinfo=IST)) == SupervisorPhase.PRE_MARKET_STAGING

    # 09:15:30 -> MARKET_OPEN_EXECUTION
    assert supervisor.determine_phase(datetime.combine(wed, time(9, 15, 30), tzinfo=IST)) == SupervisorPhase.MARKET_OPEN_EXECUTION

    # 11:30 -> INTRADAY_SURVEILLANCE
    assert supervisor.determine_phase(datetime.combine(wed, time(11, 30), tzinfo=IST)) == SupervisorPhase.INTRADAY_SURVEILLANCE

    # 15:35 -> OFF_MARKET_IDLE (brief pre-settlement buffer)
    assert supervisor.determine_phase(datetime.combine(wed, time(15, 35), tzinfo=IST)) == SupervisorPhase.OFF_MARKET_IDLE

    # 16:00 -> POST_MARKET_SETTLEMENT
    assert supervisor.determine_phase(datetime.combine(wed, time(16, 0), tzinfo=IST)) == SupervisorPhase.POST_MARKET_SETTLEMENT


def test_supervisor_morning_open_execution_idempotency(tmp_path):
    broker = PaperBroker(
        portfolio=Portfolio(initial_capital=500_000.0),
        storage_dir=tmp_path / "broker",
    )
    # Stage order in broker
    staged = StagedOrder("INFY", "BUY", "MOO", 20, 1500.0, 30050.0, 1455.0, 1590.0, 0.50, 5)
    broker.stage_order(staged, "2026-10-28")

    supervisor = AutonomousSupervisor(
        archive_root=tmp_path / "archive",
        paper_broker=broker,
    )

    t_open = datetime(2026, 10, 28, 9, 15, 30, tzinfo=IST)

    # First step at open: must execute
    ev1 = supervisor.step(now=t_open, live_prices={"INFY": 1500.0})
    assert ev1.phase == SupervisorPhase.MARKET_OPEN_EXECUTION
    assert ev1.action_taken == "MORNING_ORDERS_EXECUTED"
    assert supervisor.state.morning_orders_executed_today is True
    assert "INFY" in broker.portfolio.positions

    # Second step at open: must be idempotent and not re-execute
    ev2 = supervisor.step(now=t_open, live_prices={"INFY": 1500.0})
    assert ev2.phase == SupervisorPhase.MARKET_OPEN_EXECUTION
    assert ev2.action_taken == "ALREADY_EXECUTED_TODAY"


def test_supervisor_intraday_surveillance_and_emergency_exit(tmp_path):
    broker = PaperBroker(
        portfolio=Portfolio(initial_capital=500_000.0),
        storage_dir=tmp_path / "broker",
    )
    # Position entered
    broker.portfolio.open_position(
        symbol="TCS",
        quantity=30,
        entry_price=3000.0,
        entry_time=datetime(2026, 10, 28, 9, 30, tzinfo=IST),
        entry_costs=50.0,
        stop_loss_price=2910.0,
    )

    supervisor = AutonomousSupervisor(
        archive_root=tmp_path / "archive",
        paper_broker=broker,
    )

    t_intra = datetime(2026, 10, 28, 11, 30, tzinfo=IST)

    # Normal tick (price 3050): no trigger
    ev1 = supervisor.step(now=t_intra, live_prices={"TCS": 3050.0})
    assert ev1.phase == SupervisorPhase.INTRADAY_SURVEILLANCE
    assert ev1.details["triggers_count"] == 0
    assert "TCS" in broker.portfolio.positions

    # Stop-loss breached tick (price 2900 < 2910)
    ev2 = supervisor.step(now=t_intra, live_prices={"TCS": 2900.0})
    assert ev2.phase == SupervisorPhase.INTRADAY_SURVEILLANCE
    assert ev2.details["triggers_count"] == 1
    assert ev2.details["emergency_orders_filled"] == 1
    assert supervisor.state.emergency_exits_count == 1
    assert "TCS" not in broker.portfolio.positions


def test_supervisor_post_market_settlement(tmp_path):
    supervisor = AutonomousSupervisor(
        archive_root=tmp_path / "archive",
        dry_run=True,
    )

    t_settle = datetime(2026, 10, 28, 16, 0, tzinfo=IST)

    # Step 1: executes daily settlement
    ev1 = supervisor.step(now=t_settle)
    assert ev1.phase == SupervisorPhase.POST_MARKET_SETTLEMENT
    assert ev1.action_taken == "DAILY_SETTLEMENT_COMPLETE"
    assert supervisor.state.daily_settlement_run_today is True

    # Step 2: already run today
    ev2 = supervisor.step(now=t_settle)
    assert ev2.phase == SupervisorPhase.POST_MARKET_SETTLEMENT
    assert ev2.action_taken == "SETTLEMENT_ALREADY_RUN_TODAY"


def test_supervisor_cli_cycle_simulation_and_status():
    # 1. Cycle simulation
    code_cycle = run_supervisor_cli(["--cycle", "--dry-run"])
    assert code_cycle == 0

    # 2. Status check
    code_status = run_supervisor_cli(["--status"])
    assert code_status == 0

    # 3. Single step
    code_step = run_supervisor_cli(["--step", "--dry-run"])
    assert code_step == 0


def test_supervisor_with_angel_gateway(tmp_path):
    broker = PaperBroker(
        portfolio=Portfolio(initial_capital=500_000.0),
        storage_dir=tmp_path / "broker",
    )
    staged = StagedOrder("INFY", "BUY", "MOO", 10, 1500.0, 15025.0, 1455.0, 1590.0, 0.50, 5)
    broker.stage_order(staged, "2026-10-28")

    gateway = AngelOneExecutionGateway(sandbox_mode=True)
    gateway.authenticate()

    supervisor = AutonomousSupervisor(
        archive_root=tmp_path / "archive",
        paper_broker=broker,
        execution_gateway=gateway,
    )

    t_open = datetime(2026, 10, 28, 9, 15, 30, tzinfo=IST)
    ev = supervisor.step(now=t_open, live_prices={"INFY": 1500.0})
    assert ev.phase == SupervisorPhase.MARKET_OPEN_EXECUTION
    assert ev.action_taken == "MORNING_ORDERS_EXECUTED"
    assert ev.details["gateway_orders_routed"] == 1
    assert len(gateway.order_history) == 1
    assert gateway.order_history[0].symbol == "INFY"
