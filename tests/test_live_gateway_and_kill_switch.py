"""Unit and integration tests for Live Angel One Gateway, Emergency Kill-Switch, and Live Market Feed Adapter."""
from datetime import datetime, timezone
import json
from pathlib import Path
import pytest
import urllib.request

from app.cli import run_master_cli
from app.config.settings import AngelOneSettings
from app.daily_pipeline.briefing import StagedOrder
from app.dashboard.server import ControlCenterServer
from app.execution.angel_gateway import AngelOneExecutionGateway
from app.execution.kill_switch import EmergencyKillSwitch
from app.execution.models import ExecutionOrder, OrderSide, OrderStatus, OrderType
from app.execution.paper_broker import PaperBroker
from app.monitoring.interceptor import EmergencyOrderInterceptor
from app.monitoring.live_feed import LiveMarketFeedAdapter, LiveTick
from app.monitoring.market_state import MarketStateTracker
from app.monitoring.sentinel import PositionSentinel
from app.simulation.portfolio import Portfolio, Position


class MockSmartConnect:
    """Mock Angel One SmartConnect client for live gateway execution testing."""

    def __init__(self, api_key: str = "TEST_API_KEY"):
        self.api_key = api_key
        self.placed_orders = []
        self.cancelled_orders = []

    def generateSession(self, client_code: str, mpin: str, totp: str):
        if client_code and mpin and totp:
            return {"status": True, "message": "SUCCESS", "data": {"jwtToken": "mock_jwt", "feedToken": "mock_feed"}}
        return {"status": False, "message": "Invalid credentials"}

    def rmsLimit(self):
        return {
            "status": True,
            "data": {
                "net": "750000.00",
                "utilizedAmount": "250000.00",
            },
        }

    def position(self):
        return {
            "status": True,
            "data": [{"tradingsymbol": "INFY-EQ", "netqty": "10"}],
        }

    def placeOrder(self, order_params):
        self.placed_orders.append(order_params)
        return {"status": True, "data": {"orderid": "ANGEL_ORD_98765"}}

    def cancelOrder(self, orderid, variety):
        self.cancelled_orders.append((orderid, variety))
        return {"status": True, "message": "SUCCESS"}


def test_angel_gateway_sandbox_and_live_auth():
    # 1. Sandbox mode
    gw_sb = AngelOneExecutionGateway(sandbox_mode=True)
    assert gw_sb.authenticate() is True
    standing_sb = gw_sb.get_account_standing()
    assert standing_sb.is_live is False
    assert standing_sb.client_id == "SANDBOX_CLIENT"

    # 2. Live mode with Mock Client
    mock_client = MockSmartConnect()
    settings = AngelOneSettings("KEY", "P123456", "1234", "JBSWY3DPEHPK3PXP")
    gw_live = AngelOneExecutionGateway(settings=settings, client=mock_client, sandbox_mode=False)
    assert gw_live.authenticate() is True
    standing_live = gw_live.get_account_standing()
    assert standing_live.is_live is True
    assert standing_live.client_id == "P123456"
    assert standing_live.available_margin == 750000.00
    assert standing_live.used_margin == 250000.00
    assert standing_live.open_positions_count == 1


def test_angel_gateway_route_and_cancel_order():
    mock_client = MockSmartConnect()
    settings = AngelOneSettings("KEY", "P123456", "1234", "JBSWY3DPEHPK3PXP")
    gw = AngelOneExecutionGateway(settings=settings, client=mock_client, sandbox_mode=False)
    gw.authenticate()

    portfolio = Portfolio(initial_capital=1_000_000.0)
    order = ExecutionOrder(
        order_id="TEST-001",
        symbol="INFY",
        side=OrderSide.BUY,
        order_type=OrderType.LIMIT,
        quantity=25,
        idempotency_key="TEST:INFY:001",
        staged_at=datetime.now(timezone.utc).isoformat(),
        limit_price=1500.0,
    )

    routed = gw.route_order(order, portfolio, symbol_token="1594")
    assert routed.status == OrderStatus.SUBMITTED
    assert routed.order_id == "ANGEL_ORD_98765"
    assert len(mock_client.placed_orders) == 1
    assert mock_client.placed_orders[0]["tradingsymbol"] == "INFY-EQ"
    assert mock_client.placed_orders[0]["quantity"] == "25"

    # Test order cancellation
    ok = gw.cancel_order("ANGEL_ORD_98765")
    assert ok is True
    assert len(mock_client.cancelled_orders) == 1


def test_emergency_kill_switch_engagement(tmp_path):
    lockfile = tmp_path / "EMERGENCY_HALT.lock"
    audit_log = tmp_path / "kill_switch_audit.jsonl"
    broker = PaperBroker()

    # Stage an order using StagedOrder
    broker.stage_order(
        StagedOrder(
            symbol="RELIANCE",
            action="BUY",
            order_type="MOO",
            quantity=10,
            estimated_price=2500.0,
            estimated_cost=25000.0,
            stop_loss_price=2425.0,
            take_profit_price=2650.0,
            conviction=0.5,
            target_sessions=5,
        ),
        session_date="2026-11-04",
    )

    now_dt = datetime.now(timezone.utc)
    broker.portfolio.positions["RELIANCE"] = Position(
        symbol="RELIANCE",
        quantity=10,
        entry_price=2500.0,
        entry_time=now_dt,
        entry_costs=20.0,
        current_price=2450.0,
        highest_price=2500.0,
        lowest_price=2450.0,
    )

    ks = EmergencyKillSwitch(lockfile_path=lockfile, audit_log_path=audit_log, paper_broker=broker)
    assert ks.is_halted() is False

    # Fire kill switch
    status = ks.execute_kill(reason="CRITICAL_MARKET_CRASH", liquidate_positions=True)
    assert status.is_halted is True
    assert ks.is_halted() is True
    assert status.cancelled_orders_count == 1
    assert status.liquidated_positions_count == 1
    assert lockfile.exists()
    assert audit_log.exists()

    # Verify order cancelled and position closed in broker
    assert broker.orders[0].status == OrderStatus.CANCELLED
    assert "RELIANCE" not in broker.portfolio.positions


def test_emergency_kill_switch_reset(tmp_path):
    lockfile = tmp_path / "EMERGENCY_HALT.lock"
    audit_log = tmp_path / "kill_switch_audit.jsonl"
    ks = EmergencyKillSwitch(lockfile_path=lockfile, audit_log_path=audit_log)

    ks.execute_kill(reason="DRILL")
    assert ks.is_halted() is True

    ok = ks.reset_halt(reason="DRILL_COMPLETE")
    assert ok is True
    assert ks.is_halted() is False
    assert not lockfile.exists()

    records = [json.loads(line) for line in audit_log.read_text(encoding="utf-8").strip().split("\n")]
    assert len(records) == 2
    assert records[0]["event"] == "KILL_SWITCH_ACTIVATED"
    assert records[1]["event"] == "KILL_SWITCH_RESET"


def test_live_market_feed_adapter_tick_processing(tmp_path):
    tracker = MarketStateTracker("NSE")
    sentinel = PositionSentinel(enable_trailing_stop=True, trailing_stop_pct=0.03)
    broker = PaperBroker()
    interceptor = EmergencyOrderInterceptor(broker)

    now_dt = datetime.now(timezone.utc)
    broker.portfolio.positions["TCS"] = Position(
        symbol="TCS",
        quantity=20,
        entry_price=3500.0,
        entry_time=now_dt,
        entry_costs=50.0,
        current_price=3500.0,
        highest_price=3500.0,
        lowest_price=3500.0,
    )

    adapter = LiveMarketFeedAdapter(
        symbols=["TCS"],
        market_tracker=tracker,
        sentinel=sentinel,
        interceptor=interceptor,
        auto_intercept=True,
    )

    # 1. Normal tick pushes price up to 3600
    res1 = adapter.process_tick(LiveTick("TCS", 3600.0), portfolio=broker.portfolio)
    assert res1["triggers_count"] == 0
    assert adapter.get_latest_price("TCS") == 3600.0

    # 2. Downward tick drops price to 3450, breaching 3% trailing stop from 3600
    res2 = adapter.process_tick(LiveTick("TCS", 3450.0), portfolio=broker.portfolio)
    assert res2["triggers_count"] == 1
    assert res2["emergency_orders_executed"] == 1
    assert "TCS" not in broker.portfolio.positions


def test_master_cli_gateway_and_kill_switch_commands(capsys):
    # Gateway sandbox
    code_gw = run_master_cli(["gateway", "--sandbox"])
    assert code_gw == 0

    # Kill switch status
    code_st = run_master_cli(["kill-switch", "--status"])
    assert code_st == 0

    # Kill switch execute & reset
    code_exec = run_master_cli(["kill-switch", "--reason", "TEST_CLI_HALT", "--no-liquidate"])
    assert code_exec == 0
    code_rst = run_master_cli(["kill-switch", "--reset"])
    assert code_rst == 0


def test_dashboard_server_kill_switch_rest_api(tmp_path):
    server = ControlCenterServer(host="127.0.0.1", port=8955, archive_root=tmp_path)
    server.start()
    try:
        # 1. Check status
        url_status = "http://127.0.0.1:8955/api/kill-switch/status"
        with urllib.request.urlopen(url_status, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert data["status"] == "SUCCESS"

        # 2. Execute kill-switch
        url_exec = "http://127.0.0.1:8955/api/kill-switch/execute"
        payload = json.dumps({"reason": "TEST_REST_HALT", "liquidate": False}).encode("utf-8")
        req_exec = urllib.request.Request(url_exec, data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req_exec, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert data["status"] == "SUCCESS"
            assert data["kill_switch"]["is_halted"] is True

        # 3. Reset kill-switch
        url_rst = "http://127.0.0.1:8955/api/kill-switch/reset"
        payload_rst = json.dumps({"reason": "TEST_REST_RESET"}).encode("utf-8")
        req_rst = urllib.request.Request(url_rst, data=payload_rst, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req_rst, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            assert data["status"] == "SUCCESS"
            assert data["reset"] is True
    finally:
        server.stop()
