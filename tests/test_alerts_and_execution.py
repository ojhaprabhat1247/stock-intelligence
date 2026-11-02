"""Unit tests for multi-channel alert formatters, dispatcher, and paper broker execution gateway."""
from datetime import datetime, timezone
import json
from pathlib import Path
import pytest

from app.alerts.dispatcher import AlertDispatcher, AlertChannel
from app.alerts.formatters import AlertFormatter
from app.daily_pipeline.briefing import DailyExecutiveDigest, StagedOrder
from app.execution.models import OrderStatus, OrderSide, OrderType, ExecutionOrder
from app.execution.paper_broker import PaperBroker
from app.execution.risk import PreTradeRiskConfig, RiskGatekeeper
from app.simulation.portfolio import Portfolio


@pytest.fixture
def sample_digest():
    order = StagedOrder(
        symbol="TCS",
        action="BUY",
        order_type="MOO",
        quantity=25,
        estimated_price=3500.0,
        estimated_cost=87550.0,
        stop_loss_price=3395.0,
        take_profit_price=3710.0,
        conviction=0.55,
        target_sessions=5,
    )
    return DailyExecutiveDigest(
        session_date="2026-10-28",
        generated_at="2026-10-28 16:30:00 IST",
        next_session_date="2026-10-29",
        archive_status="CONTINUOUS_NO_GAPS",
        gaps_healed_count=0,
        benchmark_symbol="^NSEI",
        benchmark_close=24500.0,
        benchmark_change_pct=0.65,
        total_symbols_evaluated=5,
        signals_summary={"BUY": 1, "SELL": 1, "HOLD": 3},
        top_conviction_picks=[{"symbol": "TCS", "action": "BUY", "conviction": 0.55, "p_up": 0.70, "p_down": 0.15}],
        staged_orders=[order],
        portfolio_equity=1_000_000.0,
        portfolio_cash=912_450.0,
        portfolio_daily_pnl=6_500.0,
        portfolio_drawdown_pct=0.10,
        active_positions_count=1,
    )


def test_alert_formatters_telegram_discord_and_html(sample_digest):
    # 1. Telegram
    tg_text = AlertFormatter.to_telegram(sample_digest)
    assert "STOCK INTELLIGENCE BRIEFING: 2026-10-28" in tg_text
    assert "TCS" in tg_text
    assert "MOO" in tg_text
    assert "INR 1,000,000.00" in tg_text

    # 2. Discord Embed
    discord_payload = AlertFormatter.to_discord_embed(sample_digest)
    assert "embeds" in discord_payload
    embed = discord_payload["embeds"][0]
    assert "Stock Intelligence Daily Briefing" in embed["title"]
    assert len(embed["fields"]) >= 2

    # 3. HTML Email
    html = AlertFormatter.to_html_email(sample_digest)
    assert "<html>" in html
    assert "TCS" in html
    assert "MOO" not in html or "Staged Orders" in html


def test_alert_dispatcher_local_file_persistence(sample_digest, tmp_path):
    dispatcher = AlertDispatcher(local_log_dir=tmp_path / "alerts")
    results = dispatcher.dispatch_digest(sample_digest, channels=[AlertChannel.LOCAL_FILE])

    assert len(results) == 1
    assert results[0].success is True
    assert results[0].channel == AlertChannel.LOCAL_FILE

    log_file = tmp_path / "alerts" / "executive_briefings.jsonl"
    assert log_file.exists()
    lines = log_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["session_date"] == "2026-10-28"
    assert record["digest"]["portfolio_equity"] == 1_000_000.0


def test_risk_gatekeeper_enforces_limits():
    risk = RiskGatekeeper(
        PreTradeRiskConfig(
            max_single_order_value=100_000.0,
            min_portfolio_cash_buffer_pct=0.10,
            max_open_positions=2,
            max_order_quantity=500,
        )
    )

    portfolio = Portfolio(initial_capital=200_000.0)

    # 1. Zero quantity rejection
    bad_order = ExecutionOrder("O1", "INFY", OrderSide.BUY, OrderType.MARKET_ON_OPEN, quantity=0, idempotency_key="k1", staged_at="2026-10-28")
    valid, reason = risk.validate_order(bad_order, portfolio)
    assert valid is False
    assert "INVALID_QUANTITY" in reason

    # 2. Max value breach (200 shares @ ₹1000 = ₹2,00,000 > ₹1,00,000 limit)
    big_order = ExecutionOrder("O2", "INFY", OrderSide.BUY, OrderType.MARKET_ON_OPEN, quantity=200, limit_price=1000.0, idempotency_key="k2", staged_at="2026-10-28")
    valid, reason = risk.validate_order(big_order, portfolio)
    assert valid is False
    assert "ORDER_VALUE_LIMIT" in reason

    # 3. Cash buffer breach (Required ₹90,000, cash reserve requires 10% of 95,000 = ₹9,500, allocatable cash = ₹85,500)
    portfolio.cash = 95_000.0
    tight_order = ExecutionOrder("O3", "INFY", OrderSide.BUY, OrderType.MARKET_ON_OPEN, quantity=90, limit_price=1000.0, idempotency_key="k3", staged_at="2026-10-28")
    valid, reason = risk.validate_order(tight_order, portfolio)
    assert valid is False
    assert "INSUFFICIENT_ALLOCATABLE_CASH" in reason

    # 4. Valid order
    good_order = ExecutionOrder("O4", "INFY", OrderSide.BUY, OrderType.MARKET_ON_OPEN, quantity=50, limit_price=1000.0, idempotency_key="k4", staged_at="2026-10-28")
    valid, reason = risk.validate_order(good_order, portfolio)
    assert valid is True
    assert reason is None


def test_paper_broker_stage_and_execute_morning_open(tmp_path):
    broker = PaperBroker(
        portfolio=Portfolio(initial_capital=500_000.0),
        storage_dir=tmp_path / "paper",
    )

    staged = StagedOrder(
        symbol="INFY",
        action="BUY",
        order_type="MOO",
        quantity=40,
        estimated_price=1500.0,
        estimated_cost=60050.0,
        stop_loss_price=1455.0,
        take_profit_price=1590.0,
        conviction=0.60,
        target_sessions=5,
    )

    # 1. Stage order
    order = broker.stage_order(staged, session_date="2026-10-28")
    assert order.status == OrderStatus.SUBMITTED
    assert order.symbol == "INFY"

    # 2. Duplicate staging should be rejected
    dup_order = broker.stage_order(staged, session_date="2026-10-28")
    assert dup_order.status == OrderStatus.REJECTED
    assert "DUPLICATE_ORDER" in dup_order.rejection_reason

    # 3. Execute morning open at Open price = ₹1510
    filled = broker.execute_morning_open("2026-10-29", {"INFY": 1510.0})
    assert len(filled) == 1
    assert filled[0].status == OrderStatus.FILLED
    assert filled[0].fill_price > 1510.0  # Slippage added
    assert filled[0].fees_paid > 0.0

    # 4. Verify portfolio holdings
    assert "INFY" in broker.portfolio.positions
    pos = broker.portfolio.positions["INFY"]
    assert pos.quantity == 40
    assert broker.portfolio.cash < 500_000.0 - (40 * 1510.0)

    # 5. Check persisted ledger files
    orders_file = tmp_path / "paper" / "paper_orders.jsonl"
    p_file = tmp_path / "paper" / "portfolio_state.json"
    assert orders_file.exists()
    assert p_file.exists()
