"""Data models and enums for portfolio optimization, covariance estimation, and liquidity constraints."""
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Dict, List, Optional, Any


class OptimizationMethod(str, Enum):
    MAX_SHARPE = "MAX_SHARPE"
    MIN_VARIANCE = "MIN_VARIANCE"
    RISK_PARITY = "RISK_PARITY"
    INVERSE_VOLATILITY = "INVERSE_VOLATILITY"
    FRACTIONAL_KELLY = "FRACTIONAL_KELLY"
    EQUAL_WEIGHT = "EQUAL_WEIGHT"


class CovarianceEstimator(str, Enum):
    SAMPLE = "SAMPLE"
    EXPONENTIALLY_WEIGHTED = "EXPONENTIALLY_WEIGHTED"
    LEDOIT_WOLF = "LEDOIT_WOLF"


@dataclass(frozen=True)
class OptimizationConstraints:
    """Institutional portfolio risk and regulatory constraints."""
    min_weight: float = 0.0          # Long-only delivery equity constraint
    max_weight: float = 0.25         # Single-stock concentration limit (max 25%)
    cash_buffer_pct: float = 0.05    # Mandatory cash buffer (default 5%)
    risk_free_rate: float = 0.065    # Indian 10-year G-Sec rate (6.5%)
    max_turnover_pct: float = 0.35   # Turnover limit per rebalance session
    max_adtv_pct: float = 0.02       # Max 2% of 30-day ADTV capacity limit
    friction_hurdle_bps: float = 35.0  # Min alpha hurdle (35 bps) to justify turnover costs

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AllocationResult:
    """Computed portfolio weights and institutional risk diagnostics."""
    method: OptimizationMethod
    weights: Dict[str, float]
    cash_weight: float
    expected_annual_return: float
    expected_annual_volatility: float
    expected_sharpe_ratio: float
    risk_contributions: Dict[str, float]
    rebalancing_trades: Dict[str, float]
    estimated_friction_cost: float
    is_feasible: bool = True
    diagnostic_message: str = "Optimization converged successfully."

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["method"] = self.method.value
        return data
