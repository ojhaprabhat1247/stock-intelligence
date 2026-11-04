"""Data structures for alpha signals, market regimes, and ensemble decisions."""
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Dict, List, Literal, Optional


class AlphaSource(str, Enum):
    TECHNICAL_MOMENTUM = "TECHNICAL_MOMENTUM"
    MULTI_HORIZON_FORECAST = "MULTI_HORIZON_FORECAST"
    FUNDAMENTAL_VALUATION = "FUNDAMENTAL_VALUATION"
    CATALYST_EVENT = "CATALYST_EVENT"


class MarketRegime(str, Enum):
    BULL_TRENDING = "BULL_TRENDING"
    BEAR_TRENDING = "BEAR_TRENDING"
    HIGH_VOLATILITY = "HIGH_VOLATILITY"
    RANGE_BOUND_CHOP = "RANGE_BOUND_CHOP"


@dataclass(frozen=True)
class FactorSignal:
    """Individual factor signal generated from an orthogonal alpha source."""
    source: AlphaSource
    direction: float        # Normalized score in [-1.0 (strong sell), +1.0 (strong buy)]
    confidence: float       # Confidence / conviction level in [0.0, 1.0]
    horizon_sessions: int   # Target investment horizon in sessions
    rationale: str
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["source"] = self.source.value
        return data


@dataclass(frozen=True)
class EnsembleDecision:
    """Aggregated multi-factor consensus decision with Bayesian regime weighting."""
    symbol: str
    action: Literal["BUY", "SELL", "HOLD"]
    composite_score: float   # Weighted alpha score in [-1.0, +1.0]
    conviction: float        # Unified conviction in [0.0, 1.0]
    detected_regime: MarketRegime
    factor_weights: Dict[str, float]
    factor_signals: Dict[str, FactorSignal]
    stop_loss_pct: float
    take_profit_pct: float
    target_horizon_sessions: int
    factor_attribution: Dict[str, float]  # Contribution of each factor to composite score

    def to_dict(self) -> Dict[str, Any]:
        return {
            "symbol": self.symbol,
            "action": self.action,
            "composite_score": round(self.composite_score, 4),
            "conviction": round(self.conviction, 4),
            "detected_regime": self.detected_regime.value,
            "factor_weights": {k: round(v, 4) for k, v in self.factor_weights.items()},
            "factor_signals": {k: v.to_dict() for k, v in self.factor_signals.items()},
            "stop_loss_pct": round(self.stop_loss_pct, 4),
            "take_profit_pct": round(self.take_profit_pct, 4),
            "target_horizon_sessions": self.target_horizon_sessions,
            "factor_attribution": {k: round(v, 4) for k, v in self.factor_attribution.items()},
        }
