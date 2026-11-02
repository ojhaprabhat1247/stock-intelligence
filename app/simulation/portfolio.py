"""Portfolio accounting, position tracking, and execution records for quantitative simulation."""
from dataclasses import dataclass, field
from datetime import datetime, date
from typing import Literal, Optional


@dataclass
class Position:
    symbol: str
    quantity: int
    entry_price: float
    entry_time: datetime
    entry_costs: float
    current_price: float
    highest_price: float
    lowest_price: float
    holding_sessions: int = 0
    target_horizon_sessions: int = 5
    stop_loss_price: Optional[float] = None
    take_profit_price: Optional[float] = None

    def update_price(self, price: float) -> None:
        self.current_price = price
        if price > self.highest_price:
            self.highest_price = price
        if price < self.lowest_price:
            self.lowest_price = price

    def increment_session(self) -> None:
        self.holding_sessions += 1

    @property
    def cost_basis(self) -> float:
        return self.quantity * self.entry_price

    @property
    def market_value(self) -> float:
        return self.quantity * self.current_price

    @property
    def unrealized_pnl(self) -> float:
        return self.market_value - self.cost_basis

    @property
    def unrealized_return_pct(self) -> float:
        if self.cost_basis <= 0:
            return 0.0
        return (self.market_value / self.cost_basis - 1.0) * 100.0


@dataclass(frozen=True)
class Trade:
    trade_id: str
    symbol: str
    entry_time: str
    exit_time: str
    quantity: int
    entry_price: float
    exit_price: float
    holding_sessions: int
    gross_pnl: float
    total_fees: float
    net_pnl: float
    net_return_pct: float
    exit_reason: str

    def to_dict(self) -> dict:
        return {
            "trade_id": self.trade_id,
            "symbol": self.symbol,
            "entry_time": self.entry_time,
            "exit_time": self.exit_time,
            "quantity": self.quantity,
            "entry_price": round(self.entry_price, 2),
            "exit_price": round(self.exit_price, 2),
            "holding_sessions": self.holding_sessions,
            "gross_pnl": round(self.gross_pnl, 2),
            "total_fees": round(self.total_fees, 2),
            "net_pnl": round(self.net_pnl, 2),
            "net_return_pct": round(self.net_return_pct, 2),
            "exit_reason": self.exit_reason,
        }


@dataclass(frozen=True)
class EquitySnapshot:
    session_date: str
    cash: float
    holdings_value: float
    total_equity: float
    daily_pnl: float
    daily_return_pct: float
    cumulative_return_pct: float
    drawdown_pct: float
    active_positions_count: int

    def to_dict(self) -> dict:
        return {
            "session_date": self.session_date,
            "cash": round(self.cash, 2),
            "holdings_value": round(self.holdings_value, 2),
            "total_equity": round(self.total_equity, 2),
            "daily_pnl": round(self.daily_pnl, 2),
            "daily_return_pct": round(self.daily_return_pct, 4),
            "cumulative_return_pct": round(self.cumulative_return_pct, 2),
            "drawdown_pct": round(self.drawdown_pct, 2),
            "active_positions_count": self.active_positions_count,
        }


class Portfolio:
    """Manages cash, open positions, closed trade history, and equity tracking."""

    def __init__(self, initial_capital: float = 1_000_000.0):
        if initial_capital <= 0:
            raise ValueError("Initial capital must be positive.")
        self.initial_capital = float(initial_capital)
        self.cash = float(initial_capital)
        self.positions: dict[str, Position] = {}
        self.closed_trades: list[Trade] = []
        self.equity_history: list[EquitySnapshot] = []
        self.peak_equity = float(initial_capital)
        self._trade_counter = 0

    @property
    def holdings_value(self) -> float:
        return sum(pos.market_value for pos in self.positions.values())

    @property
    def total_equity(self) -> float:
        return self.cash + self.holdings_value

    def can_allocate(self, amount: float) -> bool:
        return self.cash >= amount > 0

    def open_position(
        self,
        symbol: str,
        quantity: int,
        entry_price: float,
        entry_time: datetime,
        entry_costs: float,
        target_horizon_sessions: int = 5,
        stop_loss_price: Optional[float] = None,
        take_profit_price: Optional[float] = None,
    ) -> Position:
        total_debit = (quantity * entry_price) + entry_costs
        if total_debit > self.cash:
            raise ValueError(f"Insufficient cash {self.cash:.2f} to debit {total_debit:.2f}")

        self.cash -= total_debit

        if symbol in self.positions:
            # Average down / existing position augmentation
            existing = self.positions[symbol]
            new_qty = existing.quantity + quantity
            new_cost_basis = existing.cost_basis + (quantity * entry_price)
            avg_price = new_cost_basis / new_qty
            pos = Position(
                symbol=symbol,
                quantity=new_qty,
                entry_price=avg_price,
                entry_time=existing.entry_time,
                entry_costs=existing.entry_costs + entry_costs,
                current_price=entry_price,
                highest_price=max(existing.highest_price, entry_price),
                lowest_price=min(existing.lowest_price, entry_price),
                holding_sessions=existing.holding_sessions,
                target_horizon_sessions=target_horizon_sessions,
                stop_loss_price=stop_loss_price,
                take_profit_price=take_profit_price,
            )
        else:
            pos = Position(
                symbol=symbol,
                quantity=quantity,
                entry_price=entry_price,
                entry_time=entry_time,
                entry_costs=entry_costs,
                current_price=entry_price,
                highest_price=entry_price,
                lowest_price=entry_price,
                holding_sessions=0,
                target_horizon_sessions=target_horizon_sessions,
                stop_loss_price=stop_loss_price,
                take_profit_price=take_profit_price,
            )

        self.positions[symbol] = pos
        return pos

    def close_position(
        self,
        symbol: str,
        exit_price: float,
        exit_time: datetime,
        exit_costs: float,
        exit_reason: str = "SIGNAL",
    ) -> Trade:
        if symbol not in self.positions:
            raise KeyError(f"No open position found for symbol {symbol}")

        pos = self.positions.pop(symbol)
        gross_proceeds = pos.quantity * exit_price
        net_credit = gross_proceeds - exit_costs
        self.cash += net_credit

        gross_pnl = gross_proceeds - pos.cost_basis
        total_fees = pos.entry_costs + exit_costs
        net_pnl = gross_pnl - total_fees
        net_return_pct = (net_pnl / pos.cost_basis) * 100.0 if pos.cost_basis > 0 else 0.0

        self._trade_counter += 1
        trade_id = f"TRD-{self._trade_counter:05d}"

        entry_iso = pos.entry_time.isoformat() if hasattr(pos.entry_time, "isoformat") else str(pos.entry_time)
        exit_iso = exit_time.isoformat() if hasattr(exit_time, "isoformat") else str(exit_time)

        trade = Trade(
            trade_id=trade_id,
            symbol=symbol,
            entry_time=entry_iso,
            exit_time=exit_iso,
            quantity=pos.quantity,
            entry_price=pos.entry_price,
            exit_price=exit_price,
            holding_sessions=pos.holding_sessions,
            gross_pnl=gross_pnl,
            total_fees=total_fees,
            net_pnl=net_pnl,
            net_return_pct=net_return_pct,
            exit_reason=exit_reason,
        )
        self.closed_trades.append(trade)
        return trade

    def record_snapshot(self, session_date: str) -> EquitySnapshot:
        current_eq = self.total_equity
        if current_eq > self.peak_equity:
            self.peak_equity = current_eq

        prev_eq = self.equity_history[-1].total_equity if self.equity_history else self.initial_capital
        daily_pnl = current_eq - prev_eq
        daily_return_pct = (daily_pnl / prev_eq) if prev_eq > 0 else 0.0
        cum_return_pct = (current_eq / self.initial_capital - 1.0) * 100.0
        drawdown_pct = ((current_eq - self.peak_equity) / self.peak_equity) * 100.0

        snapshot = EquitySnapshot(
            session_date=session_date,
            cash=self.cash,
            holdings_value=self.holdings_value,
            total_equity=current_eq,
            daily_pnl=daily_pnl,
            daily_return_pct=daily_return_pct,
            cumulative_return_pct=cum_return_pct,
            drawdown_pct=drawdown_pct,
            active_positions_count=len(self.positions),
        )
        self.equity_history.append(snapshot)
        return snapshot
