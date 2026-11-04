"""Executive Daily Briefing and Alert Digest Generator for trading operations."""
from dataclasses import dataclass, asdict
from datetime import datetime, date
from typing import Any, Sequence
import json


@dataclass(frozen=True)
class StagedOrder:
    symbol: str
    action: str  # BUY, SELL
    order_type: str  # MOO (Market on Open)
    quantity: int
    estimated_price: float
    estimated_cost: float
    stop_loss_price: float | None
    take_profit_price: float | None
    conviction: float
    target_sessions: int

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "action": self.action,
            "order_type": self.order_type,
            "quantity": self.quantity,
            "estimated_price": round(self.estimated_price, 2),
            "estimated_cost": round(self.estimated_cost, 2),
            "stop_loss_price": round(self.stop_loss_price, 2) if self.stop_loss_price else None,
            "take_profit_price": round(self.take_profit_price, 2) if self.take_profit_price else None,
            "conviction": round(self.conviction, 4),
            "target_sessions": self.target_sessions,
        }


@dataclass(frozen=True)
class DailyExecutiveDigest:
    session_date: str
    generated_at: str
    next_session_date: str
    archive_status: str
    gaps_healed_count: int
    benchmark_symbol: str
    benchmark_close: float | None
    benchmark_change_pct: float | None
    total_symbols_evaluated: int
    signals_summary: dict[str, int]  # {"BUY": x, "SELL": y, "HOLD": z}
    top_conviction_picks: list[dict[str, Any]]
    staged_orders: list[StagedOrder]
    portfolio_equity: float
    portfolio_cash: float
    portfolio_daily_pnl: float
    portfolio_drawdown_pct: float
    active_positions_count: int
    market_regime: str | None = None
    regime_reasoning: str | None = None
    factor_attributions: dict[str, dict[str, float]] | None = None
    optimization_weights: dict[str, float] | None = None
    risk_contributions: dict[str, float] | None = None

    def to_dict(self) -> dict:
        data = asdict(self)
        data["staged_orders"] = [o.to_dict() if hasattr(o, "to_dict") else o for o in self.staged_orders]
        return data

    def to_markdown(self) -> str:
        lines = [
            f"# Daily Executive Intelligence Briefing: {self.session_date}",
            f"> Generated at: `{self.generated_at}` | Target Execution Session: `{self.next_session_date}` (Next Open)",
            "",
            "## 1. Market & Archive Health Overview",
            f"- **Active Session**: `{self.session_date}`",
            f"- **Next Trading Session**: `{self.next_session_date}`",
            f"- **Historical Archive Status**: `{self.archive_status}` (Gaps Healed: `{self.gaps_healed_count}`)",
        ]

        if self.benchmark_close is not None:
            chg = f"{self.benchmark_change_pct:+.2f}%" if self.benchmark_change_pct is not None else "N/A"
            lines.append(f"- **Benchmark ({self.benchmark_symbol})**: `INR {self.benchmark_close:,.2f}` ({chg})")

        if self.market_regime is not None:
            lines.extend([
                "",
                "## 2. Market Regime & Factor Dynamics",
                f"- **Detected Macro Regime**: `{self.market_regime}`",
                f"- **Context**: {self.regime_reasoning or 'Dynamic Bayesian Factor Weighting Active'}",
            ])

        lines.extend([
            "",
            "## 3. Portfolio & Risk Standing",
            f"- **Total Portfolio Equity**: `INR {self.portfolio_equity:,.2f}`",
            f"- **Available Cash Buffer**: `INR {self.portfolio_cash:,.2f}`",
            f"- **Session Daily PnL**: `INR {self.portfolio_daily_pnl:+,.2f}`",
            f"- **Peak Drawdown**: `-{self.portfolio_drawdown_pct:.2f}%`",
            f"- **Active Positions**: `{self.active_positions_count}`",
            "",
            "## 4. High-Conviction Model Signals",
            f"Evaluated `{self.total_symbols_evaluated}` symbols: "
            f"**BUY: {self.signals_summary.get('BUY', 0)}** | "
            f"**SELL: {self.signals_summary.get('SELL', 0)}** | "
            f"**HOLD: {self.signals_summary.get('HOLD', 0)}**",
            "",
            "| Symbol | Action | Conviction | P(Up) | P(Down) | Target Horizon |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
        ])

        if not self.top_conviction_picks:
            lines.append("| *None* | - | - | - | - | - |")
        else:
            for p in self.top_conviction_picks:
                lines.append(
                    f"| **{p.get('symbol')}** | `{p.get('action')}` | {p.get('conviction', 0.0):+.2f} | "
                    f"{p.get('p_up', 0.0):.2f} | {p.get('p_down', 0.0):.2f} | {p.get('horizon', 5)} sessions |"
                )

        if self.optimization_weights:
            lines.extend([
                "",
                "## 5. Institutional Factor Portfolio Allocation",
                "| Symbol | Target Weight | Risk Contribution |",
                "| :--- | :--- | :--- |",
            ])
            for sym, w in sorted(self.optimization_weights.items()):
                rc = f"{self.risk_contributions.get(sym, 0.0) * 100:.1f}%" if self.risk_contributions else "N/A"
                lines.append(f"| **{sym}** | {w * 100:.1f}% | {rc} |")

        lines.extend([
            "",
            "## 6. Staged Orders for Tomorrow Morning (Market-on-Open)",
            "| Symbol | Action | Order Type | Qty | Est. Price | Total Cost | Stop Loss | Take Profit |",
            "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
        ])

        if not self.staged_orders:
            lines.append("| *No pending orders staged* | - | - | - | - | - | - | - |")
        else:
            for o in self.staged_orders:
                sl = f"INR {o.stop_loss_price:,.2f}" if o.stop_loss_price else "None"
                tp = f"INR {o.take_profit_price:,.2f}" if o.take_profit_price else "None"
                lines.append(
                    f"| **{o.symbol}** | `{o.action}` | `{o.order_type}` | {o.quantity} | "
                    f"INR {o.estimated_price:,.2f} | INR {o.estimated_cost:,.2f} | {sl} | {tp} |"
                )

        lines.append("")
        return "\n".join(lines)

    def to_ascii(self) -> str:
        sep = "=" * 76
        sub = "-" * 76
        lines = [
            sep,
            f"DAILY EXECUTIVE INTELLIGENCE BRIEFING | {self.session_date}",
            f"Generated: {self.generated_at} | Next Open: {self.next_session_date}",
            sep,
            f"Archive Integrity  : {self.archive_status} (Auto-Healed: {self.gaps_healed_count})",
        ]
        if self.market_regime is not None:
            lines.append(f"Market Regime      : {self.market_regime}")
        lines.extend([
            f"Portfolio Equity   : INR {self.portfolio_equity:,.2f} | Cash: INR {self.portfolio_cash:,.2f}",
            f"Daily PnL / DD     : INR {self.portfolio_daily_pnl:+,.2f} | Max DD: -{self.portfolio_drawdown_pct:.2f}%",
            f"Active Positions   : {self.active_positions_count}",
            sub,
            f"Signals Summary    : BUY: {self.signals_summary.get('BUY', 0)} | SELL: {self.signals_summary.get('SELL', 0)} | HOLD: {self.signals_summary.get('HOLD', 0)}",
        ])
        if self.optimization_weights:
            weights_str = ", ".join(f"{s}: {w*100:.1f}%" for s, w in sorted(self.optimization_weights.items()))
            lines.append(f"Optimal Weights    : {weights_str}")
        lines.extend([
            sub,
            "STAGED MORNING EXECUTION ORDERS (MOO):",
        ])
        if not self.staged_orders:
            lines.append("  (No morning execution orders queued)")
        else:
            for o in self.staged_orders:
                sl_str = f"SL: {o.stop_loss_price:.2f}" if o.stop_loss_price else "SL: N/A"
                tp_str = f"TP: {o.take_profit_price:.2f}" if o.take_profit_price else "TP: N/A"
                lines.append(
                    f"  -> [{o.action}] {o.symbol:<10} Qty: {o.quantity:<5} @ ~INR {o.estimated_price:<8.2f} "
                    f"Cost: INR {o.estimated_cost:<9.2f} ({sl_str}, {tp_str})"
                )
        lines.append(sep)
        return "\n".join(lines)
