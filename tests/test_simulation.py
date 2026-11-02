"""Unit and integration tests for the quantitative simulation and Indian market friction engine."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
import pytest

from app.simulation.costs import IndianMarketCostModel, CostBreakdown
from app.simulation.portfolio import Portfolio, Position, Trade, EquitySnapshot
from app.simulation.strategy import StrategyPolicy, StrategySignal, SizingModel
from app.simulation.metrics import compute_simulation_metrics
from app.simulation.engine import SimulationEngine
from app.simulation.cli import run_simulation_cli


def test_indian_market_cost_breakdown_accuracy():
    model = IndianMarketCostModel(
        brokerage_rate=0.0003,
        brokerage_cap=20.0,
        stt_rate=0.001,
        exchange_turnover_rate=0.0000297,
        sebi_turnover_rate=0.000001,
        stamp_duty_rate=0.00015,
        gst_rate=0.18,
        slippage_bps=5.0,
    )
    # 100 shares @ ₹1000 = ₹100,000 trade value
    buy_costs = model.calculate_costs(nominal_price=1000.0, quantity=100, side="BUY")
    assert buy_costs.trade_value == 100_000.0
    assert buy_costs.stt == 100.0
    assert buy_costs.brokerage == 20.0  # capped at ₹20
    assert abs(buy_costs.exchange_fee - 2.97) < 1e-4
    assert abs(buy_costs.sebi_fee - 0.10) < 1e-4
    assert abs(buy_costs.stamp_duty - 15.0) < 1e-4  # 0.015% on buy
    # GST on (20 + 2.97 + 0.10) = 23.07 * 0.18 = 4.1526
    assert abs(buy_costs.gst - 4.1526) < 1e-4
    # Slippage: 5 bps = 0.05% of 100,000 = 50.0
    assert buy_costs.slippage_cost == 50.0

    assert abs(
        buy_costs.total_friction
        - (100.0 + 20.0 + 2.97 + 0.10 + 15.0 + 4.1526 + 50.0)
    ) < 1e-4

    # Sell costs: stamp duty must be 0
    sell_costs = model.calculate_costs(nominal_price=1000.0, quantity=100, side="SELL")
    assert sell_costs.stamp_duty == 0.0
    assert abs(sell_costs.total_friction - (buy_costs.total_friction - 15.0)) < 1e-4


def test_portfolio_accounting_and_trade_lifecycle():
    portfolio = Portfolio(initial_capital=1_000_000.0)
    assert portfolio.cash == 1_000_000.0
    assert portfolio.holdings_value == 0.0
    assert portfolio.total_equity == 1_000_000.0

    # Open position: 100 shares of INFY @ ₹1500 with ₹100 fees
    pos = portfolio.open_position(
        symbol="INFY",
        quantity=100,
        entry_price=1500.0,
        entry_time=pd.Timestamp("2026-01-02"),
        entry_costs=100.0,
        target_horizon_sessions=5,
        stop_loss_price=1455.0,
        take_profit_price=1590.0,
    )

    assert portfolio.cash == 1_000_000.0 - (150_000.0 + 100.0)
    assert portfolio.holdings_value == 150_000.0
    assert portfolio.total_equity == 1_000_000.0 - 100.0  # entry friction loss
    assert pos.cost_basis == 150_000.0

    # Price updates to ₹1550
    pos.update_price(1550.0)
    pos.increment_session()
    assert pos.unrealized_pnl == 5_000.0
    assert abs(pos.unrealized_return_pct - 3.3333) < 1e-3

    # Close position @ ₹1550 with ₹100 exit fees
    trade = portfolio.close_position(
        symbol="INFY",
        exit_price=1550.0,
        exit_time=pd.Timestamp("2026-01-05"),
        exit_costs=100.0,
        exit_reason="TAKE_PROFIT",
    )

    assert len(portfolio.closed_trades) == 1
    assert trade.symbol == "INFY"
    assert trade.gross_pnl == 5_000.0
    assert trade.total_fees == 200.0
    assert trade.net_pnl == 4_800.0
    assert portfolio.cash == 1_000_000.0 + 4_800.0
    assert portfolio.holdings_value == 0.0
    assert portfolio.total_equity == 1_004_800.0


def test_strategy_policy_signal_generation_and_sizing():
    policy = StrategyPolicy(
        min_probability_up=0.55,
        min_conviction=0.15,
        exit_probability_down=0.45,
        max_positions=5,
        max_single_stock_pct=0.20,
        min_cash_pct=0.05,
    )

    # Bullish forecast
    sig_buy = policy.generate_signal("TCS", {"p_up": 0.60, "p_down": 0.20})
    assert sig_buy.action == "BUY"
    assert abs(sig_buy.conviction - 0.40) < 1e-4

    # Bearish forecast
    sig_sell = policy.generate_signal("TCS", {"p_up": 0.20, "p_down": 0.50})
    assert sig_sell.action == "SELL"

    # Neutral / low conviction
    sig_hold = policy.generate_signal("TCS", {"p_up": 0.48, "p_down": 0.40})
    assert sig_hold.action == "HOLD"

    # Position sizing test
    # Equity = 10,00,000, Cash = 10,00,000, Stock Price = ₹2000
    qty = policy.calculate_position_size(
        signal=sig_buy,
        portfolio_equity=1_000_000.0,
        available_cash=1_000_000.0,
        current_positions_count=0,
        stock_price=2000.0,
    )
    # Max allocation = 20% of 10,00,000 = 2,00,000
    # Conviction scale = 0.40 * 2.0 = 0.80 -> 2,00,000 * 0.8 = 1,60,000
    # Qty = 1,60,000 // 2000 = 80 shares
    assert qty == 80


def test_simulation_engine_zero_lookahead_execution():
    """Verify that signals generated at session Close (t) execute at session Open (t+1)."""
    dates = pd.bdate_range("2026-01-01", periods=5)
    # Day 0: 100, Day 1: Open 105, Close 110, etc.
    df = pd.DataFrame(
        {
            "Open": [100.0, 105.0, 110.0, 115.0, 120.0],
            "High": [102.0, 108.0, 112.0, 118.0, 122.0],
            "Low": [98.0, 104.0, 108.0, 114.0, 118.0],
            "Close": [101.0, 107.0, 111.0, 116.0, 121.0],
            "Volume": [1000.0] * 5,
        },
        index=dates,
    )

    day0_str = dates[0].strftime("%Y-%m-%d")
    # Buy signal generated at Day 0 close
    preds = {day0_str: {"RELIANCE": {"p_up": 0.70, "p_down": 0.10}}}

    engine = SimulationEngine(initial_capital=500_000.0)
    result = engine.run(daily_bars={"RELIANCE": df}, predictions_by_date=preds)

    # On Day 0, equity curve must show NO active positions
    day0_snap = result.equity_curve[0]
    assert day0_snap.active_positions_count == 0

    # On Day 1, position was entered at Open (price 105 + slippage)
    day1_snap = result.equity_curve[1]
    assert day1_snap.active_positions_count == 1


def test_simulation_engine_stop_loss_trigger():
    """Verify stop loss triggers on Low price intraday."""
    dates = pd.bdate_range("2026-01-01", periods=4)
    # Day 0: stable
    # Day 1: enter @ Open 100
    # Day 2: sharp dip: Low 90 (below 3% stop loss = 97)
    df = pd.DataFrame(
        {
            "Open": [100.0, 100.0, 98.0, 95.0],
            "High": [101.0, 102.0, 99.0, 96.0],
            "Low": [99.0, 98.0, 90.0, 92.0],
            "Close": [100.0, 100.0, 94.0, 94.0],
            "Volume": [1000.0] * 4,
        },
        index=dates,
    )

    day0_str = dates[0].strftime("%Y-%m-%d")
    preds = {day0_str: {"TEST_STOCK": {"p_up": 0.80, "p_down": 0.05}}}

    engine = SimulationEngine(
        policy=StrategyPolicy(default_stop_loss_pct=0.03),
        initial_capital=100_000.0,
    )
    result = engine.run(daily_bars={"TEST_STOCK": df}, predictions_by_date=preds)

    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.exit_reason == "STOP_LOSS"
    assert trade.net_pnl < 0  # stopped out with loss


def test_simulation_engine_take_profit_trigger():
    """Verify take profit triggers on High price intraday."""
    dates = pd.bdate_range("2026-01-01", periods=4)
    # Day 0: signal
    # Day 1: enter @ Open 100
    # Day 2: massive rally: High 115 (above 6% take profit = 106)
    df = pd.DataFrame(
        {
            "Open": [100.0, 100.0, 102.0, 105.0],
            "High": [101.0, 103.0, 115.0, 108.0],
            "Low": [99.0, 99.0, 101.0, 104.0],
            "Close": [100.0, 101.0, 110.0, 106.0],
            "Volume": [1000.0] * 4,
        },
        index=dates,
    )

    day0_str = dates[0].strftime("%Y-%m-%d")
    preds = {day0_str: {"TEST_STOCK": {"p_up": 0.80, "p_down": 0.05}}}

    engine = SimulationEngine(
        policy=StrategyPolicy(default_take_profit_pct=0.06),
        initial_capital=100_000.0,
    )
    result = engine.run(daily_bars={"TEST_STOCK": df}, predictions_by_date=preds)

    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.exit_reason == "TAKE_PROFIT"
    assert trade.net_pnl > 0  # profitable exit


def test_simulation_engine_horizon_expiry():
    """Verify position closes when holding sessions reach horizon limit."""
    dates = pd.bdate_range("2026-01-01", periods=6)
    df = pd.DataFrame(
        {
            "Open": [100.0] * 6,
            "High": [101.0] * 6,
            "Low": [99.0] * 6,
            "Close": [100.0] * 6,
            "Volume": [1000.0] * 6,
        },
        index=dates,
    )

    day0_str = dates[0].strftime("%Y-%m-%d")
    preds = {day0_str: {"TEST_STOCK": {"p_up": 0.80, "p_down": 0.05}}}

    engine = SimulationEngine(
        policy=StrategyPolicy(target_horizon_sessions=2, exit_on_horizon_expiry=True),
        initial_capital=100_000.0,
    )
    result = engine.run(daily_bars={"TEST_STOCK": df}, predictions_by_date=preds)

    assert len(result.trades) == 1
    trade = result.trades[0]
    assert trade.exit_reason == "HORIZON_EXPIRY"
    assert trade.holding_sessions == 2


def test_metrics_calculation_cagr_sharpe_mdd():
    # 5 sessions of steady positive returns
    snapshots = [
        EquitySnapshot("2026-01-01", 1_000_000.0, 0.0, 1_000_000.0, 0.0, 0.0, 0.0, 0.0, 0),
        EquitySnapshot("2026-01-02", 900_000.0, 110_000.0, 1_010_000.0, 10_000.0, 0.01, 1.0, 0.0, 1),
        EquitySnapshot("2026-01-05", 900_000.0, 120_000.0, 1_020_000.0, 10_000.0, 0.0099, 2.0, 0.0, 1),
        EquitySnapshot("2026-01-06", 900_000.0, 115_000.0, 1_015_000.0, -5_000.0, -0.0049, 1.5, -0.49, 1),
        EquitySnapshot("2026-01-07", 1_025_000.0, 0.0, 1_025_000.0, 10_000.0, 0.00985, 2.5, 0.0, 0),
    ]
    trades = [
        Trade("TRD-01", "INFY", "2026-01-02", "2026-01-07", 100, 1000.0, 1025.0, 3, 2500.0, 100.0, 2400.0, 2.4, "TAKE_PROFIT"),
    ]

    metrics = compute_simulation_metrics(snapshots, trades)
    assert abs(metrics.total_return_pct - 2.5) < 1e-4
    assert metrics.total_trades_count == 1
    assert metrics.winning_trades_count == 1
    assert metrics.win_rate_pct == 100.0
    assert metrics.total_friction_fees == 100.0
    assert metrics.max_drawdown_pct > 0.0


def test_simulation_cli_dry_run_and_exports(tmp_path):
    out_json = tmp_path / "metrics.json"
    out_trades = tmp_path / "trades.csv"
    out_equity = tmp_path / "equity.csv"

    args = [
        "--capital", "500000",
        "--policy-name", "TEST_CLI_POLICY",
        "--sizing", "CONVICTION_SCALED",
        "--output-json", str(out_json),
        "--export-trades", str(out_trades),
        "--export-equity", str(out_equity),
    ]

    exit_code = run_simulation_cli(args)
    assert exit_code == 0
    assert out_json.exists()
    assert out_trades.exists()
    assert out_equity.exists()

    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data["policy"] == "TEST_CLI_POLICY"
    assert "metrics" in data
    assert data["metrics"]["initial_capital"] == 500000.0
