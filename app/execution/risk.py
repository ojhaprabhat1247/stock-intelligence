"""Pre-trade risk management gatekeeper and safety constraints."""
from dataclasses import dataclass
from typing import Optional, Sequence

from app.simulation.portfolio import Portfolio
from .models import ExecutionOrder, OrderStatus, OrderSide


@dataclass(frozen=True)
class PreTradeRiskConfig:
    max_single_order_value: float = 300_000.0   # Max ₹3,00,000 per order
    min_portfolio_cash_buffer_pct: float = 0.05  # Retain at least 5% cash buffer
    max_open_positions: int = 15                # Max 15 concurrent positions
    max_order_quantity: int = 5_000             # Max shares per order


class RiskGatekeeper:
    """Enforces institutional pre-trade risk controls before routing orders to broker."""

    def __init__(self, config: Optional[PreTradeRiskConfig] = None):
        self.config = config or PreTradeRiskConfig()

    def validate_order(
        self,
        order: ExecutionOrder,
        portfolio: Portfolio,
        active_orders: Sequence[ExecutionOrder] = (),
    ) -> tuple[bool, Optional[str]]:
        # 1. Quantity sanity
        if order.quantity <= 0:
            return False, "INVALID_QUANTITY: Order quantity must be greater than zero."

        if order.quantity > self.config.max_order_quantity:
            return False, f"QUANTITY_EXCEEDED: Requested {order.quantity} shares exceeds max {self.config.max_order_quantity} limit."

        # 2. Duplicate order / Idempotency check
        for active in active_orders:
            if active.status in (OrderStatus.PENDING, OrderStatus.SUBMITTED):
                if active.idempotency_key == order.idempotency_key and active.order_id != order.order_id:
                    return False, f"DUPLICATE_ORDER: Active order {active.order_id} already exists with key {order.idempotency_key}."

        # 3. Estimated order value
        est_price = order.limit_price or order.stop_price or 1000.0
        est_val = order.quantity * est_price
        if est_val > self.config.max_single_order_value:
            return False, f"ORDER_VALUE_LIMIT: Estimated value INR {est_val:,.2f} exceeds cap INR {self.config.max_single_order_value:,.2f}."

        # 4. Portfolio position capacity
        if order.side == OrderSide.BUY:
            if len(portfolio.positions) >= self.config.max_open_positions:
                return False, f"POSITION_CAPACITY: Active positions ({len(portfolio.positions)}) reached max limit {self.config.max_open_positions}."

            # 5. Cash buffer check
            required_cash_reserve = portfolio.total_equity * self.config.min_portfolio_cash_buffer_pct
            allocatable_cash = max(0.0, portfolio.cash - required_cash_reserve)
            if est_val > allocatable_cash:
                return False, f"INSUFFICIENT_ALLOCATABLE_CASH: Required INR {est_val:,.2f} exceeds allocatable cash INR {allocatable_cash:,.2f} (buffer: INR {required_cash_reserve:,.2f})."

        return True, None
