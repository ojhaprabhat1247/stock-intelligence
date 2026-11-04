"""Unit and integration tests for multi-factor alpha ensemble, regime detection, and Bayesian weighting."""
import numpy as np
import pandas as pd
import pytest

from app.ensemble.engine import AlphaEnsembleEngine
from app.ensemble.models import (
    AlphaSource,
    MarketRegime,
    FactorSignal,
    EnsembleDecision,
)
from app.ensemble.regime import MarketRegimeDetector
from app.ensemble.cli import run_ensemble_cli


def test_regime_detector_bull_bear_and_high_vol():
    detector = MarketRegimeDetector()
    dates = pd.bdate_range("2026-01-01", periods=30)

    # 1. Bull trending series: consistent upward drift
    p_bull = 100.0 + np.linspace(0, 15, 30)
    df_bull = pd.DataFrame({"Close": p_bull}, index=dates)
    regime_bull = detector.detect_regime(df_bull)
    assert regime_bull == MarketRegime.BULL_TRENDING

    # 2. Bear trending series: consistent downward drift
    p_bear = 100.0 - np.linspace(0, 15, 30)
    df_bear = pd.DataFrame({"Close": p_bear}, index=dates)
    regime_bear = detector.detect_regime(df_bear)
    assert regime_bear == MarketRegime.BEAR_TRENDING

    # 3. High volatility series: large random swings
    np.random.seed(42)
    p_vol = 100.0 * np.exp(np.cumsum(np.random.normal(0, 0.04, 30)))
    df_vol = pd.DataFrame({"Close": p_vol}, index=dates)
    regime_vol = detector.detect_regime(df_vol)
    assert regime_vol == MarketRegime.HIGH_VOLATILITY


def test_ensemble_engine_bayesian_weighting():
    engine = AlphaEnsembleEngine()

    signals = [
        FactorSignal(AlphaSource.TECHNICAL_MOMENTUM, 0.5, 0.8, 5, "Tech momentum"),
        FactorSignal(AlphaSource.MULTI_HORIZON_FORECAST, 0.6, 0.9, 5, "Forecast up"),
        FactorSignal(AlphaSource.FUNDAMENTAL_VALUATION, 0.3, 0.7, 21, "Value discount"),
        FactorSignal(AlphaSource.CATALYST_EVENT, 0.2, 0.6, 5, "Catalyst event"),
    ]

    # In BULL_TRENDING: Technical and Forecast have highest weight (0.35 each)
    dec_bull = engine.evaluate("RELIANCE", signals, explicit_regime=MarketRegime.BULL_TRENDING)
    assert dec_bull.action == "BUY"
    assert dec_bull.composite_score > 0.20
    assert dec_bull.factor_weights[AlphaSource.TECHNICAL_MOMENTUM.value] == 0.35
    assert dec_bull.factor_weights[AlphaSource.MULTI_HORIZON_FORECAST.value] == 0.35

    # In HIGH_VOLATILITY: Fundamental valuation weight increases to 0.40
    dec_vol = engine.evaluate("RELIANCE", signals, explicit_regime=MarketRegime.HIGH_VOLATILITY)
    assert dec_vol.factor_weights[AlphaSource.FUNDAMENTAL_VALUATION.value] == 0.40


def test_factor_attribution_conservation():
    engine = AlphaEnsembleEngine()

    signals = [
        FactorSignal(AlphaSource.TECHNICAL_MOMENTUM, 0.4, 0.75, 5, "Tech"),
        FactorSignal(AlphaSource.MULTI_HORIZON_FORECAST, -0.2, 0.80, 5, "Fcst"),
        FactorSignal(AlphaSource.FUNDAMENTAL_VALUATION, 0.5, 0.60, 21, "Val"),
    ]

    dec = engine.evaluate("INFY", signals)
    sum_attr = sum(dec.factor_attribution.values())
    # Mathematical invariant: sum of factor attributions == composite score
    assert abs(sum_attr - dec.composite_score) < 1e-6


def test_ensemble_decision_regime_risk_scaling():
    engine = AlphaEnsembleEngine()
    signals = [FactorSignal(AlphaSource.TECHNICAL_MOMENTUM, 0.5, 0.8, 5, "Tech")]

    # High volatility regime expands stop loss to 5% and take profit to 10%
    dec_vol = engine.evaluate("TCS", signals, explicit_regime=MarketRegime.HIGH_VOLATILITY)
    assert dec_vol.stop_loss_pct == 0.05
    assert dec_vol.take_profit_pct == 0.10

    # Bear trending regime tightens stop loss to 2.5%
    dec_bear = engine.evaluate("TCS", signals, explicit_regime=MarketRegime.BEAR_TRENDING)
    assert dec_bear.stop_loss_pct == 0.025
    assert dec_bear.take_profit_pct == 0.05


def test_ensemble_cli_execution():
    code = run_ensemble_cli(["--symbols", "INFY,RELIANCE,TCS", "--dry-run"])
    assert code == 0
