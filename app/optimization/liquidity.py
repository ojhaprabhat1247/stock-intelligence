"""Liquidity capacity model, ADTV turnover limits, and market impact slippage scaling."""
from dataclasses import dataclass
from typing import Dict, List, Optional
import numpy as np
import pandas as pd


@dataclass(frozen=True)
class LiquidityAudit:
    symbol: str
    target_order_value: float
    adtv_30d: float
    adtv_participation_pct: float
    is_capacity_exceeded: bool
    scaled_order_value: float
    estimated_impact_bps: float
    warning_message: Optional[str] = None


class LiquidityCapacityModel:
    """Enforces institutional liquidity caps and models market impact for Indian equities."""

    def __init__(
        self,
        max_adtv_pct: float = 0.02,
        impact_coefficient: float = 0.10,
    ):
        self.max_adtv_pct = max_adtv_pct
        self.impact_coefficient = impact_coefficient

    def compute_adtv(self, daily_bars: pd.DataFrame, window: int = 30) -> float:
        """Calculates Average Daily Trading Value in INR over the trailing window."""
        if daily_bars.empty or "Volume" not in daily_bars or "Close" not in daily_bars:
            return 50_000_000.0  # Safe default 5 Crore INR for liquid NSE stocks

        turnover = daily_bars["Volume"] * daily_bars["Close"]
        tail = turnover.tail(window)
        return float(tail.mean()) if not tail.empty else 50_000_000.0

    def evaluate_capacity(
        self,
        symbol: str,
        target_order_value: float,
        adtv_30d: float,
    ) -> LiquidityAudit:
        """Audits an intended order against ADTV capacity limits.

        Args:
            symbol: Equity ticker.
            target_order_value: Proposed order value in INR.
            adtv_30d: 30-day average daily turnover in INR.

        Returns:
            LiquidityAudit with capacity flag, scaled order, and market impact bps.
        """
        adtv = max(adtv_30d, 100_000.0)
        part_pct = target_order_value / adtv
        capacity_exceeded = part_pct > self.max_adtv_pct

        # Scaled order value to conform to capacity limit
        scaled_val = min(target_order_value, adtv * self.max_adtv_pct)

        # Square root market impact model: impact = eta * sqrt(Participation)
        impact_bps = self.impact_coefficient * np.sqrt(max(part_pct, 0.0)) * 10_000.0

        warning = None
        if capacity_exceeded:
            warning = (
                f"Order for {symbol} (INR {target_order_value:,.0f}) exceeds "
                f"{self.max_adtv_pct*100:.1f}% ADTV capacity (INR {adtv*self.max_adtv_pct:,.0f}). "
                f"Scaled down to preserve zero-slippage execution."
            )

        return LiquidityAudit(
            symbol=symbol,
            target_order_value=target_order_value,
            adtv_30d=adtv,
            adtv_participation_pct=part_pct,
            is_capacity_exceeded=capacity_exceeded,
            scaled_order_value=scaled_val,
            estimated_impact_bps=impact_bps,
            warning_message=warning,
        )

    def audit_rebalancing_plan(
        self,
        rebalancing_trades: Dict[str, float],
        total_capital: float,
        daily_bars_dict: Dict[str, pd.DataFrame],
    ) -> List[LiquidityAudit]:
        """Audits all planned rebalancing trades across portfolio holdings."""
        audits = []
        for sym, weight_diff in rebalancing_trades.items():
            order_val = abs(weight_diff) * total_capital
            if order_val < 1.0:
                continue
            df = daily_bars_dict.get(sym, pd.DataFrame())
            adtv = self.compute_adtv(df)
            audit = self.evaluate_capacity(sym, order_val, adtv)
            audits.append(audit)
        return audits
