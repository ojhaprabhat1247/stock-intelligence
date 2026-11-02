"""Zero-lookahead quantitative portfolio simulation engine.

Simulates strict chronological trading:
- Signals generated at session Close (t)
- Orders executed at next session Open (t+1) with slippage and Indian exchange fees
- Intraday High/Low checks for stop-loss and take-profit triggers
- Horizon expiry exits at session Close
- Daily equity curve mark-to-market tracking
"""
from dataclasses import dataclass
from datetime import datetime, date
from typing import Any, Dict, List, Optional, Sequence
import pandas as pd

from .costs import IndianMarketCostModel
from .metrics import SimulationPerformanceSummary, compute_simulation_metrics
from .portfolio import Portfolio, Trade, EquitySnapshot
from .strategy import StrategyPolicy, StrategySignal


@dataclass
class PendingOrder:
    symbol: str
    signal: StrategySignal
    target_sessions: int
    stop_loss_pct: Optional[float]
    take_profit_pct: Optional[float]


@dataclass(frozen=True)
class SimulationResult:
    policy_name: str
    initial_capital: float
    ending_equity: float
    metrics: SimulationPerformanceSummary
    trades: list[Trade]
    equity_curve: list[EquitySnapshot]
    signals_generated_count: int

    def summary_table(self) -> str:
        m = self.metrics
        lines = [
            "=" * 68,
            f"SIMULATION PERFORMANCE SUMMARY: {self.policy_name}",
            "=" * 68,
            f"Initial Capital      : INR {m.initial_capital:,.2f}",
            f"Ending Equity        : INR {m.ending_equity:,.2f}",
            f"Net Total PnL        : INR {m.total_net_pnl:,.2f} ({m.total_return_pct:+.2f}%)",
            f"CAGR (Annualized)    : {m.annualized_return_cagr_pct:+.2f}%",
            f"Annualized Volatility: {m.annualized_volatility_pct:.2f}%",
            f"Sharpe Ratio (Rf=6.5%): {m.sharpe_ratio:.2f}",
            f"Sortino Ratio        : {m.sortino_ratio:.2f}",
            f"Calmar Ratio         : {m.calmar_ratio:.2f}",
            f"Max Drawdown (MDD)   : -{m.max_drawdown_pct:.2f}% ({m.max_drawdown_duration_sessions} sessions)",
            "-" * 68,
            f"Benchmark Return     : {m.benchmark_total_return_pct:+.2f}%",
            f"Alpha / Beta         : Alpha: {m.alpha_pct:+.2f}% | Beta: {m.beta:.2f}",
            "-" * 68,
            f"Total Trades         : {m.total_trades_count} (Win: {m.winning_trades_count}, Loss: {m.losing_trades_count})",
            f"Win Rate             : {m.win_rate_pct:.1f}%",
            f"Profit Factor        : {m.profit_factor:.2f}",
            f"Payoff Ratio         : {m.payoff_ratio:.2f}",
            f"Avg Holding Sessions : {m.average_holding_sessions:.1f} sessions",
            f"Total Fees / Friction: INR {m.total_friction_fees:,.2f}",
            "=" * 68,
        ]
        return "\n".join(lines)


class SimulationEngine:
    def __init__(
        self,
        policy: StrategyPolicy | None = None,
        cost_model: IndianMarketCostModel | None = None,
        initial_capital: float = 1_000_000.0,
    ):
        self.policy = policy or StrategyPolicy()
        self.cost_model = cost_model or IndianMarketCostModel()
        self.initial_capital = initial_capital

    def run(
        self,
        daily_bars: Dict[str, pd.DataFrame],
        predictions_by_date: Dict[str, Dict[str, Any]],
        benchmark_symbol: str = "^NSEI",
    ) -> SimulationResult:
        """Runs chronological multi-asset simulation.

        Args:
            daily_bars: dict mapping symbol -> DataFrame with DatetimeIndex and columns:
                        ['Open', 'High', 'Low', 'Close', 'Volume']
            predictions_by_date: dict mapping session_date_str -> {symbol: prediction_payload}
            benchmark_symbol: symbol used to evaluate alpha and market benchmark curve
        """
        portfolio = Portfolio(initial_capital=self.initial_capital)

        # 1. Determine all unified trading sessions in chronological order
        all_dates = set()
        for df in daily_bars.values():
            if not df.empty:
                for idx in df.index:
                    d_str = idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10]
                    all_dates.add(d_str)

        sorted_sessions = sorted(all_dates)
        if not sorted_sessions:
            raise ValueError("No price bars found in daily_bars.")

        pending_buy_orders: list[PendingOrder] = []
        signals_count = 0

        # Benchmark tracking
        bench_df = daily_bars.get(benchmark_symbol)
        bench_curve: list[float] = []

        for session in sorted_sessions:
            session_dt = datetime.fromisoformat(session)

            # -------------------------------------------------------------
            # Stage A: Execute Pending Orders at Open (t)
            # -------------------------------------------------------------
            remaining_pending = []
            for order in pending_buy_orders:
                sym = order.symbol
                df = daily_bars.get(sym)
                if df is None:
                    continue

                # Find row for current session
                day_rows = df[df.index.astype(str).str.startswith(session)]
                if day_rows.empty:
                    # Session missing for this stock, carry over order
                    remaining_pending.append(order)
                    continue

                bar = day_rows.iloc[0]
                open_price = float(bar["Open"])
                high_price = float(bar["High"])
                low_price = float(bar["Low"])

                # Calculate position size
                quantity = self.policy.calculate_position_size(
                    signal=order.signal,
                    portfolio_equity=portfolio.total_equity,
                    available_cash=portfolio.cash,
                    current_positions_count=len(portfolio.positions),
                    stock_price=open_price,
                )

                if quantity > 0:
                    exec_price = self.cost_model.compute_execution_price(open_price, "BUY")
                    costs = self.cost_model.calculate_costs(open_price, quantity, "BUY")

                    # Check cash constraint
                    if portfolio.can_allocate((quantity * exec_price) + costs.total_friction):
                        stop_price = (
                            open_price * (1.0 - order.stop_loss_pct)
                            if order.stop_loss_pct
                            else None
                        )
                        target_price = (
                            open_price * (1.0 + order.take_profit_pct)
                            if order.take_profit_pct
                            else None
                        )

                        portfolio.open_position(
                            symbol=sym,
                            quantity=quantity,
                            entry_price=exec_price,
                            entry_time=session_dt,
                            entry_costs=costs.total_friction,
                            target_horizon_sessions=order.target_sessions,
                            stop_loss_price=stop_price,
                            take_profit_price=target_price,
                        )

            pending_buy_orders = remaining_pending

            # -------------------------------------------------------------
            # Stage B: Intraday Stop Loss / Take Profit Check
            # -------------------------------------------------------------
            symbols_to_close = []
            for sym, pos in list(portfolio.positions.items()):
                df = daily_bars.get(sym)
                if df is None:
                    continue
                day_rows = df[df.index.astype(str).str.startswith(session)]
                if day_rows.empty:
                    continue

                bar = day_rows.iloc[0]
                low_price = float(bar["Low"])
                high_price = float(bar["High"])

                # Check Stop Loss (Triggered on Low)
                if pos.stop_loss_price and low_price <= pos.stop_loss_price:
                    exit_price = pos.stop_loss_price
                    symbols_to_close.append((sym, exit_price, "STOP_LOSS"))
                # Check Take Profit (Triggered on High)
                elif pos.take_profit_price and high_price >= pos.take_profit_price:
                    exit_price = pos.take_profit_price
                    symbols_to_close.append((sym, exit_price, "TAKE_PROFIT"))

            for sym, exit_p, reason in symbols_to_close:
                if sym in portfolio.positions:
                    pos = portfolio.positions[sym]
                    exec_p = self.cost_model.compute_execution_price(exit_p, "SELL")
                    costs = self.cost_model.calculate_costs(exit_p, pos.quantity, "SELL")
                    portfolio.close_position(
                        symbol=sym,
                        exit_price=exec_p,
                        exit_time=session_dt,
                        exit_costs=costs.total_friction,
                        exit_reason=reason,
                    )

            # -------------------------------------------------------------
            # Stage C: Session Horizon Expiry & Reversal Exits
            # -------------------------------------------------------------
            session_preds = predictions_by_date.get(session, {})
            expiry_to_close = []

            for sym, pos in list(portfolio.positions.items()):
                pos.increment_session()
                df = daily_bars.get(sym)
                if df is None:
                    continue
                day_rows = df[df.index.astype(str).str.startswith(session)]
                if day_rows.empty:
                    continue
                close_price = float(day_rows.iloc[0]["Close"])
                pos.update_price(close_price)

                # Horizon expiry check
                if self.policy.exit_on_horizon_expiry and pos.holding_sessions >= pos.target_horizon_sessions:
                    expiry_to_close.append((sym, close_price, "HORIZON_EXPIRY"))
                elif self.policy.exit_on_signal_reversal and sym in session_preds:
                    sig = self.policy.generate_signal(sym, session_preds[sym])
                    if sig.action == "SELL":
                        expiry_to_close.append((sym, close_price, "SIGNAL_REVERSAL"))

            for sym, exit_p, reason in expiry_to_close:
                if sym in portfolio.positions:
                    pos = portfolio.positions[sym]
                    exec_p = self.cost_model.compute_execution_price(exit_p, "SELL")
                    costs = self.cost_model.calculate_costs(exit_p, pos.quantity, "SELL")
                    portfolio.close_position(
                        symbol=sym,
                        exit_price=exec_p,
                        exit_time=session_dt,
                        exit_costs=costs.total_friction,
                        exit_reason=reason,
                    )

            # -------------------------------------------------------------
            # Stage D: Mark to Market & Record Daily Equity Snapshot
            # -------------------------------------------------------------
            portfolio.record_snapshot(session)

            # Record benchmark value
            if bench_df is not None:
                b_rows = bench_df[bench_df.index.astype(str).str.startswith(session)]
                if not b_rows.empty:
                    bench_curve.append(float(b_rows.iloc[0]["Close"]))
                elif bench_curve:
                    bench_curve.append(bench_curve[-1])

            # -------------------------------------------------------------
            # Stage E: Generate New Signals at Close (t) -> Queue for Open (t+1)
            # -------------------------------------------------------------
            for sym, pred in session_preds.items():
                if sym in portfolio.positions:
                    continue  # Already holding position
                sig = self.policy.generate_signal(sym, pred)
                signals_count += 1
                if sig.action == "BUY":
                    pending_buy_orders.append(
                        PendingOrder(
                            symbol=sym,
                            signal=sig,
                            target_sessions=sig.target_horizon_sessions,
                            stop_loss_pct=sig.stop_loss_pct,
                            take_profit_pct=sig.take_profit_pct,
                        )
                    )

        # Compute full metrics
        metrics = compute_simulation_metrics(
            equity_history=portfolio.equity_history,
            closed_trades=portfolio.closed_trades,
            benchmark_equity=bench_curve if len(bench_curve) == len(portfolio.equity_history) else None,
        )

        return SimulationResult(
            policy_name=self.policy.name,
            initial_capital=self.initial_capital,
            ending_equity=portfolio.total_equity,
            metrics=metrics,
            trades=portfolio.closed_trades,
            equity_curve=portfolio.equity_history,
            signals_generated_count=signals_count,
        )
