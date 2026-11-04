"""Quantitative trading strategy policies, sizing models, and signal generation."""
from dataclasses import dataclass
from enum import Enum
from typing import Any, Literal, Optional


class SizingModel(str, Enum):
    EQUAL_WEIGHT = "EQUAL_WEIGHT"
    CONVICTION_SCALED = "CONVICTION_SCALED"
    VOLATILITY_INVERSE = "VOLATILITY_INVERSE"
    OPTIMAL_SHARPE = "OPTIMAL_SHARPE"
    RISK_PARITY = "RISK_PARITY"


@dataclass(frozen=True)
class StrategySignal:
    symbol: str
    action: Literal["BUY", "SELL", "HOLD"]
    conviction: float
    probability_up: float
    probability_down: float
    target_horizon_sessions: int = 5
    stop_loss_pct: Optional[float] = None
    take_profit_pct: Optional[float] = None
    metadata: Optional[dict[str, Any]] = None


@dataclass(frozen=True)
class StrategyPolicy:
    name: str = "CONVICTION_MOMENTUM_V1"
    sizing_model: SizingModel = SizingModel.CONVICTION_SCALED
    min_probability_up: float = 0.50
    min_conviction: float = 0.15           # p_up - p_down >= 0.15
    exit_probability_down: float = 0.45    # exit if p_down exceeds this
    max_positions: int = 10
    max_single_stock_pct: float = 0.20     # Max 20% in any single name
    min_cash_pct: float = 0.05             # Keep 5% cash buffer
    default_stop_loss_pct: float = 0.03    # 3% stop loss
    default_take_profit_pct: float = 0.06  # 6% take profit
    target_horizon_sessions: int = 5       # 5 sessions short-term horizon
    exit_on_horizon_expiry: bool = True
    exit_on_signal_reversal: bool = True

    def generate_signal(self, symbol: str, prediction_payload: dict[str, Any]) -> StrategySignal:
        """Parses model probabilities (from snapshot or diagnostics) into a StrategySignal."""
        # Handles various payload schemas: direct probabilities, distribution, or forecast horizons
        prob_up = 0.0
        prob_down = 0.0

        # Schema 1: Direct probabilities dict
        if "probabilities" in prediction_payload:
            probs = prediction_payload["probabilities"]
            prob_up = float(probs.get("UPSIDE", probs.get("up", 0.0)))
            prob_down = float(probs.get("DOWNSIDE", probs.get("down", 0.0)))
        elif "probability_up" in prediction_payload:
            prob_up = float(prediction_payload["probability_up"])
            prob_down = float(prediction_payload.get("probability_down", 0.0))
        elif "horizons" in prediction_payload:
            # Multi-horizon forecast payload
            h_data = prediction_payload["horizons"]
            # Look for matching target horizon (e.g. short_term for 5 sessions)
            target_key = "short_term" if self.target_horizon_sessions <= 5 else "medium_term"
            h_info = h_data.get(target_key, {})
            probs = h_info.get("probabilities", {})
            prob_up = float(probs.get("UPSIDE", probs.get("up", 0.0)))
            prob_down = float(probs.get("DOWNSIDE", probs.get("down", 0.0)))
        elif "p_up" in prediction_payload:
            prob_up = float(prediction_payload["p_up"])
            prob_down = float(prediction_payload.get("p_down", 0.0))

        conviction = prob_up - prob_down

        if prob_up >= self.min_probability_up and conviction >= self.min_conviction:
            action: Literal["BUY", "SELL", "HOLD"] = "BUY"
        elif prob_down >= self.exit_probability_down or conviction < -self.min_conviction:
            action = "SELL"
        else:
            action = "HOLD"

        return StrategySignal(
            symbol=symbol,
            action=action,
            conviction=conviction,
            probability_up=prob_up,
            probability_down=prob_down,
            target_horizon_sessions=self.target_horizon_sessions,
            stop_loss_pct=self.default_stop_loss_pct,
            take_profit_pct=self.default_take_profit_pct,
            metadata={"raw": prediction_payload},
        )

    def calculate_position_size(
        self,
        signal: StrategySignal,
        portfolio_equity: float,
        available_cash: float,
        current_positions_count: int,
        stock_price: float,
        atr: Optional[float] = None,
    ) -> int:
        """Determines quantity of shares to purchase according to sizing model."""
        if stock_price <= 0 or signal.action != "BUY":
            return 0

        if current_positions_count >= self.max_positions:
            return 0

        # Retain cash buffer
        allocatable_cash = max(0.0, available_cash - (portfolio_equity * self.min_cash_pct))
        if allocatable_cash <= stock_price:
            return 0

        # Maximum capital allowed for this single position
        max_capital = portfolio_equity * self.max_single_stock_pct

        if self.sizing_model == SizingModel.EQUAL_WEIGHT:
            target_slot = portfolio_equity / max(1, self.max_positions)
            target_capital = min(target_slot, max_capital, allocatable_cash)
        elif self.sizing_model == SizingModel.CONVICTION_SCALED:
            # Scale allocation linearly between 50% and 100% of single stock limit based on conviction
            scale = max(0.5, min(1.0, signal.conviction * 2.0))
            target_capital = min(max_capital * scale, allocatable_cash)
        elif self.sizing_model == SizingModel.VOLATILITY_INVERSE:
            if atr and atr > 0:
                # 1% equity risk divided by 2*ATR
                risk_amount = portfolio_equity * 0.01
                shares_by_risk = risk_amount / (2.0 * atr)
                target_capital = min(shares_by_risk * stock_price, max_capital, allocatable_cash)
            else:
                target_capital = min(portfolio_equity / max(1, self.max_positions), max_capital, allocatable_cash)
        elif self.sizing_model in (SizingModel.OPTIMAL_SHARPE, SizingModel.RISK_PARITY):
            # Scale proportionally to conviction and volatility budget
            conv_scale = max(0.4, min(1.0, signal.conviction * 2.5))
            target_capital = min(max_capital * conv_scale, allocatable_cash)
        else:
            target_capital = min(portfolio_equity / max(1, self.max_positions), allocatable_cash)

        quantity = int(target_capital // stock_price)
        return max(0, quantity)
