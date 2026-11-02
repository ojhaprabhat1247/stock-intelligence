"""Paper trading broker gateway for executing staged orders with real Indian market frictions."""
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Dict, List, Optional

from app.daily_pipeline.briefing import StagedOrder
from app.simulation.costs import IndianMarketCostModel
from app.simulation.portfolio import Portfolio, Position, Trade
from .models import ExecutionOrder, OrderSide, OrderStatus, OrderType
from .risk import PreTradeRiskConfig, RiskGatekeeper


class PaperBroker:
    """Simulates live broker order execution, position maintenance, and audit ledger persistence."""

    def __init__(
        self,
        portfolio: Optional[Portfolio] = None,
        risk_config: Optional[PreTradeRiskConfig] = None,
        cost_model: Optional[IndianMarketCostModel] = None,
        storage_dir: Path = Path("storage/paper_broker"),
    ):
        self.portfolio = portfolio or Portfolio(initial_capital=1_000_000.0)
        self.risk_gatekeeper = RiskGatekeeper(risk_config)
        self.cost_model = cost_model or IndianMarketCostModel()
        self.storage_dir = Path(storage_dir)
        self.orders: List[ExecutionOrder] = []
        self._order_counter = 0

    def stage_order(self, staged: StagedOrder, session_date: str) -> ExecutionOrder:
        """Translates a StagedOrder from daily pipeline into an ExecutionOrder."""
        self._order_counter += 1
        order_id = f"ORD-{session_date.replace('-', '')}-{self._order_counter:04d}"
        idempotency_key = f"{session_date}:{staged.symbol}:{staged.action}:{staged.order_type}"

        order = ExecutionOrder(
            order_id=order_id,
            symbol=staged.symbol,
            side=OrderSide(staged.action),
            order_type=OrderType(staged.order_type),
            quantity=staged.quantity,
            idempotency_key=idempotency_key,
            staged_at=datetime.now(timezone.utc).isoformat(),
            limit_price=staged.estimated_price,
            stop_price=staged.stop_loss_price,
            status=OrderStatus.PENDING,
        )

        # Risk validation
        is_valid, reason = self.risk_gatekeeper.validate_order(
            order=order,
            portfolio=self.portfolio,
            active_orders=self.orders,
        )

        if is_valid:
            order.status = OrderStatus.SUBMITTED
            order.submitted_at = datetime.now(timezone.utc).isoformat()
        else:
            order.status = OrderStatus.REJECTED
            order.rejection_reason = reason

        self.orders.append(order)
        self._persist_orders()
        return order

    def execute_morning_open(
        self,
        session_date: str,
        open_prices: Dict[str, float],
    ) -> List[ExecutionOrder]:
        """Executes all pending SUBMITTED MOO orders using actual morning open prices."""
        filled_orders: List[ExecutionOrder] = []
        now_iso = datetime.now(timezone.utc).isoformat()
        now_dt = datetime.now(timezone.utc)

        for order in self.orders:
            if order.status != OrderStatus.SUBMITTED or order.order_type != OrderType.MARKET_ON_OPEN:
                continue

            open_p = open_prices.get(order.symbol)
            if open_p is None or open_p <= 0:
                continue

            side_str = "BUY" if order.side == OrderSide.BUY else "SELL"
            exec_price = self.cost_model.compute_execution_price(open_p, side_str)
            costs = self.cost_model.calculate_costs(open_p, order.quantity, side_str)

            if order.side == OrderSide.BUY:
                total_cost = (order.quantity * exec_price) + costs.total_friction
                if self.portfolio.can_allocate(total_cost):
                    self.portfolio.open_position(
                        symbol=order.symbol,
                        quantity=order.quantity,
                        entry_price=exec_price,
                        entry_time=now_dt,
                        entry_costs=costs.total_friction,
                        stop_loss_price=order.stop_price,
                    )
                    order.status = OrderStatus.FILLED
                    order.fill_price = exec_price
                    order.filled_quantity = order.quantity
                    order.fees_paid = costs.total_friction
                    order.filled_at = now_iso
                    filled_orders.append(order)
                else:
                    order.status = OrderStatus.REJECTED
                    order.rejection_reason = "INSUFFICIENT_FUNDS_AT_EXECUTION"
            elif order.side == OrderSide.SELL:
                if order.symbol in self.portfolio.positions:
                    self.portfolio.close_position(
                        symbol=order.symbol,
                        exit_price=exec_price,
                        exit_time=now_dt,
                        exit_costs=costs.total_friction,
                        exit_reason="MOO_EXECUTION",
                    )
                    order.status = OrderStatus.FILLED
                    order.fill_price = exec_price
                    order.filled_quantity = order.quantity
                    order.fees_paid = costs.total_friction
                    order.filled_at = now_iso
                    filled_orders.append(order)

        self._persist_orders()
        self._persist_portfolio()
        return filled_orders

    def execute_emergency_exit(
        self,
        symbol: str,
        exit_price: float,
        reason: str = "EMERGENCY_TRIGGER",
    ) -> Optional[ExecutionOrder]:
        """Directly executes an immediate intraday market exit for capital protection."""
        if symbol not in self.portfolio.positions:
            return None

        pos = self.portfolio.positions[symbol]
        exec_price = self.cost_model.compute_execution_price(exit_price, "SELL")
        costs = self.cost_model.calculate_costs(exit_price, pos.quantity, "SELL")
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()

        self.portfolio.close_position(
            symbol=symbol,
            exit_price=exec_price,
            exit_time=now_dt,
            exit_costs=costs.total_friction,
            exit_reason=reason,
        )

        order = ExecutionOrder(
            order_id=f"EMERGENCY-{symbol}-{int(now_dt.timestamp())}",
            symbol=symbol,
            side=OrderSide.SELL,
            order_type=OrderType.LIMIT,
            quantity=pos.quantity,
            idempotency_key=f"{symbol}:EMERGENCY:{int(now_dt.timestamp())}",
            staged_at=now_iso,
            submitted_at=now_iso,
            filled_at=now_iso,
            limit_price=exit_price,
            fill_price=exec_price,
            filled_quantity=pos.quantity,
            fees_paid=costs.total_friction,
            status=OrderStatus.FILLED,
        )
        self.orders.append(order)
        self._persist_orders()
        self._persist_portfolio()
        return order

    def _persist_orders(self) -> None:
        try:
            self.storage_dir.mkdir(parents=True, exist_ok=True)
            log_path = self.storage_dir / "paper_orders.jsonl"
            lines = [json.dumps(o.to_dict()) + "\n" for o in self.orders]
            log_path.write_text("".join(lines), encoding="utf-8")
        except Exception:
            pass

    def _persist_portfolio(self) -> None:
        try:
            self.storage_dir.mkdir(parents=True, exist_ok=True)
            p_path = self.storage_dir / "portfolio_state.json"
            data = {
                "initial_capital": self.portfolio.initial_capital,
                "cash": self.portfolio.cash,
                "holdings_value": self.portfolio.holdings_value,
                "total_equity": self.portfolio.total_equity,
                "positions_count": len(self.portfolio.positions),
                "closed_trades_count": len(self.portfolio.closed_trades),
            }
            p_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception:
            pass
