"""Quantitative performance evaluation, risk analytics, and equity curve statistics."""
from dataclasses import dataclass, asdict
import math
from typing import Sequence
import numpy as np

from .portfolio import EquitySnapshot, Trade


@dataclass(frozen=True)
class SimulationPerformanceSummary:
    initial_capital: float
    ending_equity: float
    total_net_pnl: float
    total_return_pct: float
    annualized_return_cagr_pct: float
    annualized_volatility_pct: float
    sharpe_ratio: float
    sortino_ratio: float
    calmar_ratio: float
    max_drawdown_pct: float
    max_drawdown_duration_sessions: int
    benchmark_total_return_pct: float
    alpha_pct: float
    beta: float

    # Trade statistics
    total_trades_count: int
    winning_trades_count: int
    losing_trades_count: int
    win_rate_pct: float
    profit_factor: float
    payoff_ratio: float
    average_trade_net_pnl: float
    average_holding_sessions: float
    total_friction_fees: float

    def to_dict(self) -> dict:
        return {k: round(v, 4) if isinstance(v, float) else v for k, v in asdict(self).items()}


def compute_simulation_metrics(
    equity_history: Sequence[EquitySnapshot],
    closed_trades: Sequence[Trade],
    benchmark_equity: Sequence[float] | None = None,
    risk_free_rate: float = 0.065,  # 6.5% Indian sovereign risk-free baseline
    annual_sessions: int = 252,
) -> SimulationPerformanceSummary:
    if not equity_history:
        return SimulationPerformanceSummary(
            initial_capital=0.0,
            ending_equity=0.0,
            total_net_pnl=0.0,
            total_return_pct=0.0,
            annualized_return_cagr_pct=0.0,
            annualized_volatility_pct=0.0,
            sharpe_ratio=0.0,
            sortino_ratio=0.0,
            calmar_ratio=0.0,
            max_drawdown_pct=0.0,
            max_drawdown_duration_sessions=0,
            benchmark_total_return_pct=0.0,
            alpha_pct=0.0,
            beta=1.0,
            total_trades_count=0,
            winning_trades_count=0,
            losing_trades_count=0,
            win_rate_pct=0.0,
            profit_factor=0.0,
            payoff_ratio=0.0,
            average_trade_net_pnl=0.0,
            average_holding_sessions=0.0,
            total_friction_fees=0.0,
        )

    initial_capital = equity_history[0].total_equity - equity_history[0].daily_pnl
    if initial_capital <= 0:
        initial_capital = equity_history[0].cash or 1_000_000.0

    ending_equity = equity_history[-1].total_equity
    total_net_pnl = ending_equity - initial_capital
    total_return_pct = (ending_equity / initial_capital - 1.0) * 100.0

    n_sessions = len(equity_history)
    years = max(1 / annual_sessions, n_sessions / annual_sessions)

    # CAGR
    if ending_equity > 0:
        cagr = ((ending_equity / initial_capital) ** (1.0 / years) - 1.0) * 100.0
    else:
        cagr = -100.0

    # Daily returns series
    daily_returns = np.array([snap.daily_return_pct for snap in equity_history], dtype=float)

    # Volatility
    daily_std = float(np.std(daily_returns, ddof=1)) if len(daily_returns) > 1 else 0.0
    annualized_vol = daily_std * math.sqrt(annual_sessions) * 100.0

    # Risk-free daily rate
    daily_rf = (1.0 + risk_free_rate) ** (1.0 / annual_sessions) - 1.0

    # Sharpe ratio
    excess_returns = daily_returns - daily_rf
    if daily_std > 1e-8:
        sharpe = float(np.mean(excess_returns) / daily_std * math.sqrt(annual_sessions))
    else:
        sharpe = 0.0

    # Sortino ratio (downside deviation)
    negative_excess = np.minimum(0.0, excess_returns)
    downside_variance = np.mean(negative_excess ** 2)
    downside_std = math.sqrt(float(downside_variance)) if downside_variance > 0 else 0.0
    if downside_std > 1e-8:
        sortino = float(np.mean(excess_returns) / downside_std * math.sqrt(annual_sessions))
    else:
        sortino = 0.0

    # Max Drawdown & Duration
    peak = initial_capital
    max_dd = 0.0
    curr_dd_duration = 0
    max_dd_duration = 0

    for snap in equity_history:
        eq = snap.total_equity
        if eq >= peak:
            peak = eq
            curr_dd_duration = 0
        else:
            dd = (eq - peak) / peak
            if dd < max_dd:
                max_dd = dd
            curr_dd_duration += 1
            if curr_dd_duration > max_dd_duration:
                max_dd_duration = curr_dd_duration

    max_dd_pct = abs(max_dd) * 100.0

    # Calmar ratio
    calmar = (cagr / max_dd_pct) if max_dd_pct > 1e-4 else 0.0

    # Benchmark & Alpha/Beta
    bench_return_pct = 0.0
    beta = 1.0
    alpha = 0.0

    if benchmark_equity and len(benchmark_equity) == n_sessions and benchmark_equity[0] > 0:
        b_init = benchmark_equity[0]
        b_end = benchmark_equity[-1]
        bench_return_pct = (b_end / b_init - 1.0) * 100.0

        b_returns = np.diff(benchmark_equity) / benchmark_equity[:-1]
        p_returns = daily_returns[1:] if len(daily_returns) > 1 else np.array([0.0])

        if len(b_returns) > 1 and np.var(b_returns) > 1e-8:
            cov = float(np.cov(p_returns, b_returns)[0, 1])
            var_b = float(np.var(b_returns, ddof=1))
            beta = cov / var_b
            bench_cagr = ((b_end / b_init) ** (1.0 / years) - 1.0) * 100.0
            alpha = cagr - (risk_free_rate * 100.0 + beta * (bench_cagr - risk_free_rate * 100.0))

    # Trade stats
    total_trades = len(closed_trades)
    winners = [t for t in closed_trades if t.net_pnl > 0]
    losers = [t for t in closed_trades if t.net_pnl < 0]

    win_count = len(winners)
    loss_count = len(losers)
    win_rate = (win_count / total_trades * 100.0) if total_trades > 0 else 0.0

    gross_gains = sum(t.net_pnl for t in winners)
    gross_losses = abs(sum(t.net_pnl for t in losers))

    profit_factor = (gross_gains / gross_losses) if gross_losses > 0 else (99.0 if gross_gains > 0 else 0.0)

    avg_win = (gross_gains / win_count) if win_count > 0 else 0.0
    avg_loss = (gross_losses / loss_count) if loss_count > 0 else 0.0
    payoff_ratio = (avg_win / avg_loss) if avg_loss > 0 else 0.0

    avg_net_pnl = (sum(t.net_pnl for t in closed_trades) / total_trades) if total_trades > 0 else 0.0
    avg_hold = (sum(t.holding_sessions for t in closed_trades) / total_trades) if total_trades > 0 else 0.0
    total_fees = sum(t.total_fees for t in closed_trades)

    return SimulationPerformanceSummary(
        initial_capital=initial_capital,
        ending_equity=ending_equity,
        total_net_pnl=total_net_pnl,
        total_return_pct=total_return_pct,
        annualized_return_cagr_pct=cagr,
        annualized_volatility_pct=annualized_vol,
        sharpe_ratio=sharpe,
        sortino_ratio=sortino,
        calmar_ratio=calmar,
        max_drawdown_pct=max_dd_pct,
        max_drawdown_duration_sessions=max_dd_duration,
        benchmark_total_return_pct=bench_return_pct,
        alpha_pct=alpha,
        beta=beta,
        total_trades_count=total_trades,
        winning_trades_count=win_count,
        losing_trades_count=loss_count,
        win_rate_pct=win_rate,
        profit_factor=profit_factor,
        payoff_ratio=payoff_ratio,
        average_trade_net_pnl=avg_net_pnl,
        average_holding_sessions=avg_hold,
        total_friction_fees=total_fees,
    )
