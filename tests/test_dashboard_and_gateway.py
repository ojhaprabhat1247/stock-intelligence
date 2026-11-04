"""Unit and integration tests for Angel One execution gateway and dashboard control center."""
import json
import urllib.request
import urllib.error
import pytest

from app.dashboard.server import ControlCenterServer
from app.execution.angel_gateway import AngelOneExecutionGateway
from app.execution.models import ExecutionOrder, OrderSide, OrderStatus, OrderType
from app.execution.risk import PreTradeRiskConfig
from app.simulation.portfolio import Portfolio


def test_angel_gateway_sandbox_execution_and_standing():
    gateway = AngelOneExecutionGateway(sandbox_mode=True)
    assert gateway.authenticate() is True

    portfolio = Portfolio(initial_capital=500_000.0)
    standing = gateway.get_account_standing(portfolio)
    assert standing.available_margin == 500_000.0
    assert standing.is_live is False

    order = ExecutionOrder(
        order_id="TEST-001",
        symbol="INFY",
        side=OrderSide.BUY,
        order_type=OrderType.MARKET_ON_OPEN,
        quantity=20,
        idempotency_key="TEST:INFY:BUY:MOO",
        staged_at="2026-10-30T10:00:00",
        limit_price=1500.0,
    )

    routed = gateway.route_order(order, portfolio)
    assert routed.status == OrderStatus.FILLED
    assert routed.fill_price == 1500.0
    assert routed.filled_quantity == 20


def test_angel_gateway_risk_rejection():
    # Strict cap of ₹50,000
    risk = PreTradeRiskConfig(max_single_order_value=50_000.0)
    gateway = AngelOneExecutionGateway(risk_config=risk, sandbox_mode=True)
    portfolio = Portfolio(initial_capital=500_000.0)

    # 100 shares @ ₹1000 = ₹1,00,000 > ₹50,000
    big_order = ExecutionOrder(
        order_id="TEST-002",
        symbol="TCS",
        side=OrderSide.BUY,
        order_type=OrderType.MARKET_ON_OPEN,
        quantity=100,
        idempotency_key="TEST:TCS:BUY:MOO",
        staged_at="2026-10-30T10:00:00",
        limit_price=1000.0,
    )

    routed = gateway.route_order(big_order, portfolio)
    assert routed.status == OrderStatus.REJECTED
    assert "ORDER_VALUE_LIMIT" in routed.rejection_reason


def test_dashboard_server_http_and_rest_endpoints(tmp_path):
    port = 8899
    server = ControlCenterServer(host="127.0.0.1", port=port, archive_root=tmp_path / "archive")
    server.start()

    base_url = f"http://127.0.0.1:{port}"

    try:
        # 1. GET / (UI HTML)
        with urllib.request.urlopen(f"{base_url}/", timeout=5) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "Stock Intelligence OS" in html
            assert "equityChart" in html

        # 2. GET /api/status (JSON)
        with urllib.request.urlopen(f"{base_url}/api/status", timeout=5) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert "server_time" in data
            assert "portfolio" in data
            assert "equity_curve" in data

        # 3. GET /api/portfolio
        with urllib.request.urlopen(f"{base_url}/api/portfolio", timeout=5) as resp:
            assert resp.status == 200
            p_data = json.loads(resp.read().decode("utf-8"))
            assert p_data["cash"] > 0

        # 4. POST /api/alerts/dispatch
        req = urllib.request.Request(f"{base_url}/api/alerts/dispatch", data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert resp.status == 200
            a_data = json.loads(resp.read().decode("utf-8"))
            assert a_data["status"] == "SUCCESS"

        # 5. POST /api/simulation/run
        sim_payload = json.dumps({"stop_loss": 0.03, "take_profit": 0.06, "horizon": 5}).encode("utf-8")
        sim_req = urllib.request.Request(f"{base_url}/api/simulation/run", data=sim_payload, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(sim_req, timeout=5) as resp:
            assert resp.status == 200
            s_data = json.loads(resp.read().decode("utf-8"))
            assert s_data["status"] == "SUCCESS"
            assert "metrics" in s_data
            assert "sharpe_ratio" in s_data["metrics"]

        # 6. GET /api/supervisor/status
        with urllib.request.urlopen(f"{base_url}/api/supervisor/status", timeout=5) as resp:
            assert resp.status == 200
            sup_data = json.loads(resp.read().decode("utf-8"))
            assert "current_phase" in sup_data
            assert "surveillance_ticks" in sup_data

        # 7. POST /api/supervisor/step
        step_req = urllib.request.Request(f"{base_url}/api/supervisor/step", data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(step_req, timeout=10) as resp:
            assert resp.status == 200
            step_data = json.loads(resp.read().decode("utf-8"))
            assert step_data["status"] == "SUCCESS"
            assert "event" in step_data

        # 8. POST /api/optimization/allocate
        opt_payload = json.dumps({"symbols": ["INFY", "RELIANCE", "TCS"], "method": "MAX_SHARPE", "capital": 1000000}).encode("utf-8")
        opt_req = urllib.request.Request(f"{base_url}/api/optimization/allocate", data=opt_payload, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(opt_req, timeout=10) as resp:
            assert resp.status == 200
            opt_data = json.loads(resp.read().decode("utf-8"))
            assert opt_data["status"] == "SUCCESS"
            assert "allocation" in opt_data
            assert "weights" in opt_data["allocation"]
            assert opt_data["allocation"]["expected_sharpe_ratio"] > 0.0

        # 9. POST /api/ensemble/evaluate
        ens_payload = json.dumps({"symbols": ["INFY", "RELIANCE", "TCS"]}).encode("utf-8")
        ens_req = urllib.request.Request(f"{base_url}/api/ensemble/evaluate", data=ens_payload, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(ens_req, timeout=10) as resp:
            assert resp.status == 200
            ens_data = json.loads(resp.read().decode("utf-8"))
            assert ens_data["status"] == "SUCCESS"
            assert "decisions" in ens_data
            assert len(ens_data["decisions"]) == 3

    finally:
        server.stop()
