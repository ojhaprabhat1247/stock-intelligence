"""Realistic Indian Equity Market (NSE) transaction cost and friction models.

Computes exact regulatory and broker transaction costs for delivery/cash equities:
- Securities Transaction Tax (STT): 0.1% on Buy and Sell for delivery.
- Brokerage: Configurable (default: min(₹20, 0.03%) discount broker model or bps).
- Exchange Transaction Charges: 0.00297% (NSE).
- SEBI Turnover Charges: 0.0001% (₹10 per crore).
- Stamp Duty: 0.015% on Buy only.
- GST: 18% on (Brokerage + Exchange Charges + SEBI Charges).
- Slippage: Modeled in basis points (bps) applied to execution price.
"""
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class CostBreakdown:
    trade_value: float
    stt: float
    brokerage: float
    exchange_fee: float
    sebi_fee: float
    stamp_duty: float
    gst: float
    slippage_cost: float
    total_friction: float

    def to_dict(self) -> dict[str, float]:
        return {
            "trade_value": round(self.trade_value, 2),
            "stt": round(self.stt, 2),
            "brokerage": round(self.brokerage, 2),
            "exchange_fee": round(self.exchange_fee, 2),
            "sebi_fee": round(self.sebi_fee, 2),
            "stamp_duty": round(self.stamp_duty, 2),
            "gst": round(self.gst, 2),
            "slippage_cost": round(self.slippage_cost, 2),
            "total_friction": round(self.total_friction, 2),
        }


class IndianMarketCostModel:
    """Computes transaction costs according to Indian exchange regulatory standards."""

    def __init__(
        self,
        brokerage_rate: float = 0.0003,      # 0.03% or ₹20 cap
        brokerage_cap: float = 20.0,         # ₹20 max per executed order
        stt_rate: float = 0.001,             # 0.1% delivery
        exchange_turnover_rate: float = 0.0000297,  # 0.00297% NSE
        sebi_turnover_rate: float = 0.000001,       # ₹10 per crore
        stamp_duty_rate: float = 0.00015,           # 0.015% on buy
        gst_rate: float = 0.18,                     # 18%
        slippage_bps: float = 5.0,                  # 5 bps = 0.05%
    ):
        self.brokerage_rate = brokerage_rate
        self.brokerage_cap = brokerage_cap
        self.stt_rate = stt_rate
        self.exchange_turnover_rate = exchange_turnover_rate
        self.sebi_turnover_rate = sebi_turnover_rate
        self.stamp_duty_rate = stamp_duty_rate
        self.gst_rate = gst_rate
        self.slippage_bps = slippage_bps

    def compute_execution_price(self, price: float, side: Literal["BUY", "SELL"]) -> float:
        """Applies slippage penalty to raw price."""
        slippage_factor = (self.slippage_bps * 1e-4)
        if side == "BUY":
            return price * (1.0 + slippage_factor)
        else:
            return price * (1.0 - slippage_factor)

    def calculate_costs(
        self,
        nominal_price: float,
        quantity: int,
        side: Literal["BUY", "SELL"],
    ) -> CostBreakdown:
        if quantity <= 0 or nominal_price <= 0:
            return CostBreakdown(0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

        trade_value = nominal_price * quantity
        slippage_factor = (self.slippage_bps * 1e-4)
        slippage_cost = trade_value * slippage_factor

        # Brokerage: min(cap, rate * value)
        raw_brokerage = self.brokerage_rate * trade_value
        brokerage = min(self.brokerage_cap, raw_brokerage) if self.brokerage_cap > 0 else raw_brokerage

        # STT: 0.1% for delivery on both Buy & Sell
        stt = self.stt_rate * trade_value

        # Exchange turnover & SEBI
        exchange_fee = self.exchange_turnover_rate * trade_value
        sebi_fee = self.sebi_turnover_rate * trade_value

        # Stamp duty: Buy only
        stamp_duty = (self.stamp_duty_rate * trade_value) if side == "BUY" else 0.0

        # GST: 18% on (Brokerage + Exchange fee + SEBI fee)
        gst = self.gst_rate * (brokerage + exchange_fee + sebi_fee)

        total_friction = stt + brokerage + exchange_fee + sebi_fee + stamp_duty + gst + slippage_cost

        return CostBreakdown(
            trade_value=trade_value,
            stt=stt,
            brokerage=brokerage,
            exchange_fee=exchange_fee,
            sebi_fee=sebi_fee,
            stamp_duty=stamp_duty,
            gst=gst,
            slippage_cost=slippage_cost,
            total_friction=total_friction,
        )
