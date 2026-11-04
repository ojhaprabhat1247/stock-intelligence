"""Master Alpha Signal Ensemble Engine with Dynamic Bayesian Regime Weighting."""
from typing import Any, Dict, List, Optional
import numpy as np
import pandas as pd

from .models import (
    AlphaSource,
    MarketRegime,
    FactorSignal,
    EnsembleDecision,
)
from .regime import MarketRegimeDetector


class AlphaEnsembleEngine:
    """Combines orthogonal alpha sources with regime-conditioned Bayesian factor weighting."""

    # Default Bayesian regime-conditioned factor weights
    DEFAULT_REGIME_WEIGHTS: Dict[MarketRegime, Dict[AlphaSource, float]] = {
        MarketRegime.BULL_TRENDING: {
            AlphaSource.TECHNICAL_MOMENTUM: 0.35,
            AlphaSource.MULTI_HORIZON_FORECAST: 0.35,
            AlphaSource.FUNDAMENTAL_VALUATION: 0.15,
            AlphaSource.CATALYST_EVENT: 0.15,
        },
        MarketRegime.BEAR_TRENDING: {
            AlphaSource.FUNDAMENTAL_VALUATION: 0.35,
            AlphaSource.MULTI_HORIZON_FORECAST: 0.25,
            AlphaSource.TECHNICAL_MOMENTUM: 0.25,
            AlphaSource.CATALYST_EVENT: 0.15,
        },
        MarketRegime.HIGH_VOLATILITY: {
            AlphaSource.FUNDAMENTAL_VALUATION: 0.40,
            AlphaSource.CATALYST_EVENT: 0.25,
            AlphaSource.MULTI_HORIZON_FORECAST: 0.20,
            AlphaSource.TECHNICAL_MOMENTUM: 0.15,
        },
        MarketRegime.RANGE_BOUND_CHOP: {
            AlphaSource.TECHNICAL_MOMENTUM: 0.30,
            AlphaSource.FUNDAMENTAL_VALUATION: 0.30,
            AlphaSource.MULTI_HORIZON_FORECAST: 0.25,
            AlphaSource.CATALYST_EVENT: 0.15,
        },
    }

    def __init__(
        self,
        regime_weights: Optional[Dict[MarketRegime, Dict[AlphaSource, float]]] = None,
        buy_threshold: float = 0.18,
        sell_threshold: float = -0.18,
        min_conviction: float = 0.25,
    ):
        self.regime_weights = regime_weights or self.DEFAULT_REGIME_WEIGHTS
        self.buy_threshold = buy_threshold
        self.sell_threshold = sell_threshold
        self.min_conviction = min_conviction
        self.regime_detector = MarketRegimeDetector()

    def evaluate(
        self,
        symbol: str,
        signals: List[FactorSignal],
        market_bars: Optional[pd.DataFrame] = None,
        explicit_regime: Optional[MarketRegime] = None,
    ) -> EnsembleDecision:
        """Aggregates orthogonal factor signals into a unified trading consensus.

        Args:
            symbol: Target equity ticker.
            signals: List of FactorSignal instances from available alpha models.
            market_bars: Historical daily bars of benchmark index (^NSEI) for regime detection.
            explicit_regime: Optional forced regime override.

        Returns:
            EnsembleDecision with action, composite score, conviction, and attribution.
        """
        # 1. Determine prevailing market regime
        if explicit_regime:
            regime = explicit_regime
        elif market_bars is not None and not market_bars.empty:
            regime = self.regime_detector.detect_regime(market_bars)
        else:
            regime = MarketRegime.BULL_TRENDING

        regime_weight_map = self.regime_weights.get(regime, self.DEFAULT_REGIME_WEIGHTS[MarketRegime.BULL_TRENDING])

        # 2. Map and normalize factor signals
        sig_map: Dict[AlphaSource, FactorSignal] = {}
        for s in signals:
            sig_map[s.source] = s

        # 3. Dynamic Bayesian Weight Normalization across available factors
        available_sources = list(sig_map.keys())
        if not available_sources:
            # Fallback when no signals available
            return EnsembleDecision(
                symbol=symbol,
                action="HOLD",
                composite_score=0.0,
                conviction=0.0,
                detected_regime=regime,
                factor_weights={},
                factor_signals={},
                stop_loss_pct=0.03,
                take_profit_pct=0.06,
                target_horizon_sessions=5,
                factor_attribution={},
            )

        raw_weights = {src: regime_weight_map.get(src, 0.25) for src in available_sources}
        sum_weights = sum(raw_weights.values())
        norm_weights = {src: (w / sum_weights) for src, w in raw_weights.items()} if sum_weights > 0 else {src: 1.0 / len(available_sources) for src in available_sources}

        # 4. Compute Weighted Composite Score and Attribution
        composite_score = 0.0
        overall_conviction = 0.0
        attribution: Dict[str, float] = {}

        for src, sig in sig_map.items():
            w = norm_weights[src]
            factor_contribution = w * sig.direction * sig.confidence
            composite_score += factor_contribution
            overall_conviction += w * sig.confidence
            attribution[src.value] = factor_contribution

        composite_score = float(np.clip(composite_score, -1.0, 1.0))
        overall_conviction = float(np.clip(overall_conviction, 0.0, 1.0))

        # 5. Formulate Decision Action
        if composite_score >= self.buy_threshold and overall_conviction >= self.min_conviction:
            action = "BUY"
        elif composite_score <= self.sell_threshold and overall_conviction >= self.min_conviction:
            action = "SELL"
        else:
            action = "HOLD"

        # 6. Regime-Conditioned Risk Parameters (Stop Loss & Take Profit)
        if regime == MarketRegime.HIGH_VOLATILITY:
            sl_pct = 0.05   # Wider stops in volatile regimes to avoid stop-outs
            tp_pct = 0.10   # Higher reward target
            horizon = 8
        elif regime == MarketRegime.BEAR_TRENDING:
            sl_pct = 0.025  # Tighter defensive stops in bear regime
            tp_pct = 0.05
            horizon = 4
        else:
            sl_pct = 0.03   # Standard 3% SL / 6% TP
            tp_pct = 0.06
            horizon = 5

        return EnsembleDecision(
            symbol=symbol,
            action=action,
            composite_score=composite_score,
            conviction=overall_conviction,
            detected_regime=regime,
            factor_weights={src.value: w for src, w in norm_weights.items()},
            factor_signals={src.value: s for src, s in sig_map.items()},
            stop_loss_pct=sl_pct,
            take_profit_pct=tp_pct,
            target_horizon_sessions=horizon,
            factor_attribution=attribution,
        )
