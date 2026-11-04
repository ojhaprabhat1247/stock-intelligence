"""Execution orders, order statuses, and trade accounting dataclasses."""
from dataclasses import dataclass, asdict
from enum import Enum
from typing import Optional


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    SUBMITTED = "SUBMITTED"
    FILLED = "FILLED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    MARKET = "MARKET"
    MARKET_ON_OPEN = "MOO"
    LIMIT = "LIMIT"
    STOP_LOSS = "SL"


@dataclass
class ExecutionOrder:
    order_id: str
    symbol: str
    side: OrderSide
    order_type: OrderType
    quantity: int
    idempotency_key: str
    staged_at: str
    limit_price: Optional[float] = None
    stop_price: Optional[float] = None
    submitted_at: Optional[str] = None
    filled_at: Optional[str] = None
    fill_price: Optional[float] = None
    filled_quantity: int = 0
    fees_paid: float = 0.0
    status: OrderStatus = OrderStatus.PENDING
    rejection_reason: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)
