"""Intraday position sentinel for tracking stop-loss, take-profit, and trailing stop triggers."""
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from enum import Enum
from typing import Dict, List, Optional

from app.simulation.portfolio import Portfolio, Position


class TriggerType(str, Enum):
    STOP_LOSS = "STOP_LOSS"
    TAKE_PROFIT = "TAKE_PROFIT"
    TRAILING_STOP = "TRAILING_STOP"
    VOLATILITY_SHOCK = "VOLATILITY_SHOCK"


@dataclass(frozen=True)
class TriggerEvent:
    symbol: str
    trigger_type: TriggerType
    trigger_price: float
    current_price: float
    quantity: int
    unrealized_pnl_pct: float
    timestamp: str
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class SentinelEvaluationReport:
    evaluated_at: str
    active_positions_count: int
    triggers: List[TriggerEvent]
    trailing_stops_updated: List[Dict[str, float]]

    def to_dict(self) -> dict:
        return {
            "evaluated_at": self.evaluated_at,
            "active_positions_count": self.active_positions_count,
            "triggers": [t.to_dict() for t in self.triggers],
            "trailing_stops_updated": self.trailing_stops_updated,
        }


class PositionSentinel:
    """Surveys active portfolio positions against live market prices in real-time."""

    def __init__(
        self,
        enable_trailing_stop: bool = True,
        trailing_stop_pct: float = 0.03,  # 3% trailing stop from peak
        volatility_shock_threshold_pct: float = 0.05,  # 5% rapid plunge
    ):
        self.enable_trailing_stop = enable_trailing_stop
        self.trailing_stop_pct = trailing_stop_pct
        self.volatility_shock_threshold = volatility_shock_threshold_pct

    def evaluate(
        self,
        portfolio: Portfolio,
        live_prices: Dict[str, float],
        now: Optional[datetime] = None,
    ) -> SentinelEvaluationReport:
        now_dt = now or datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        triggers: List[TriggerEvent] = []
        trailing_updates: List[Dict[str, float]] = []

        for symbol, pos in portfolio.positions.items():
            ltp = live_prices.get(symbol)
            if ltp is None or ltp <= 0:
                continue

            # Update position price & highs
            pos.update_price(ltp)

            # 1. Trailing Stop Management
            if self.enable_trailing_stop and pos.highest_price > pos.entry_price:
                trail_stop = pos.highest_price * (1.0 - self.trailing_stop_pct)
                if pos.stop_loss_price is None or trail_stop > pos.stop_loss_price:
                    old_sl = pos.stop_loss_price
                    pos.stop_loss_price = trail_stop
                    trailing_updates.append({
                        "symbol": symbol,
                        "old_stop_loss": round(old_sl, 2) if old_sl else 0.0,
                        "new_trailing_stop": round(trail_stop, 2),
                        "peak_price": round(pos.highest_price, 2),
                    })

            # 2. Check Stop Loss / Trailing Stop Trigger
            if pos.stop_loss_price and ltp <= pos.stop_loss_price:
                is_trailing = (pos.highest_price > pos.entry_price) and (pos.stop_loss_price > pos.entry_price * 0.98)
                t_type = TriggerType.TRAILING_STOP if is_trailing else TriggerType.STOP_LOSS
                pnl_pct = pos.unrealized_return_pct

                triggers.append(
                    TriggerEvent(
                        symbol=symbol,
                        trigger_type=t_type,
                        trigger_price=pos.stop_loss_price,
                        current_price=ltp,
                        quantity=pos.quantity,
                        unrealized_pnl_pct=pnl_pct,
                        timestamp=now_iso,
                        message=f"{t_type.value} hit for {symbol} @ INR {ltp:,.2f} (Target Stop: INR {pos.stop_loss_price:,.2f}, PnL: {pnl_pct:+.2f}%)",
                    )
                )

            # 3. Check Take Profit Trigger
            elif pos.take_profit_price and ltp >= pos.take_profit_price:
                pnl_pct = pos.unrealized_return_pct
                triggers.append(
                    TriggerEvent(
                        symbol=symbol,
                        trigger_type=TriggerType.TAKE_PROFIT,
                        trigger_price=pos.take_profit_price,
                        current_price=ltp,
                        quantity=pos.quantity,
                        unrealized_pnl_pct=pnl_pct,
                        timestamp=now_iso,
                        message=f"TAKE_PROFIT target reached for {symbol} @ INR {ltp:,.2f} (Target: INR {pos.take_profit_price:,.2f}, PnL: {pnl_pct:+.2f}%)",
                    )
                )

            # 4. Volatility Shock Detection (single-candle collapse)
            if ltp < pos.entry_price * (1.0 - self.volatility_shock_threshold):
                pnl_pct = pos.unrealized_return_pct
                triggers.append(
                    TriggerEvent(
                        symbol=symbol,
                        trigger_type=TriggerType.VOLATILITY_SHOCK,
                        trigger_price=pos.entry_price * (1.0 - self.volatility_shock_threshold),
                        current_price=ltp,
                        quantity=pos.quantity,
                        unrealized_pnl_pct=pnl_pct,
                        timestamp=now_iso,
                        message=f"SEVERE VOLATILITY SHOCK detected on {symbol}: price dropped to INR {ltp:,.2f} (Loss: {pnl_pct:+.2f}%)",
                    )
                )

        return SentinelEvaluationReport(
            evaluated_at=now_iso,
            active_positions_count=len(portfolio.positions),
            triggers=triggers,
            trailing_stops_updated=trailing_updates,
        )
