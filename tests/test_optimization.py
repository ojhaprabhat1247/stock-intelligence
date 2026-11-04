"""Unit and integration tests for the institutional factor portfolio optimizer and liquidity models."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
import pytest

from app.optimization.covariance import compute_covariance_matrix
from app.optimization.engine import PortfolioOptimizer
from app.optimization.liquidity import LiquidityCapacityModel
from app.optimization.models import (
    OptimizationMethod,
    CovarianceEstimator,
    OptimizationConstraints,
)
from app.optimization.cli import run_optimization_cli


@pytest.fixture
def synthetic_returns():
    """Generates 3-asset synthetic returns with distinct drifts and volatilities."""
    np.random.seed(42)
    t_obs = 100
    dates = pd.bdate_range("2026-01-01", periods=t_obs)

    r_infy = np.random.normal(0.0004, 0.012, t_obs)
    r_rel = np.random.normal(0.0008, 0.018, t_obs)
    r_tcs = np.random.normal(0.0006, 0.014, t_obs)

    df = pd.DataFrame(
        {"INFY": r_infy, "RELIANCE": r_rel, "TCS": r_tcs},
        index=dates,
    )
    return df


def test_covariance_estimators_positive_definite(synthetic_returns):
    for est in [CovarianceEstimator.SAMPLE, CovarianceEstimator.EXPONENTIALLY_WEIGHTED, CovarianceEstimator.LEDOIT_WOLF]:
        cov = compute_covariance_matrix(synthetic_returns, estimator=est, annualize=True)
        assert cov.shape == (3, 3)
        # Symmetry check: cov == cov.T
        assert np.allclose(cov, cov.T, atol=1e-8)
        # Positive definite: all eigenvalues > 0
        eigvals = np.linalg.eigvalsh(cov)
        assert np.all(eigvals > 0), f"{est} produced non-positive eigenvalue: {eigvals}"


def test_portfolio_optimizer_max_sharpe(synthetic_returns):
    exp_returns = synthetic_returns.mean().values * 252
    cov = compute_covariance_matrix(synthetic_returns, estimator=CovarianceEstimator.LEDOIT_WOLF)

    constraints = OptimizationConstraints(
        cash_buffer_pct=0.05,
        max_weight=0.50,
        risk_free_rate=0.065,
    )
    optimizer = PortfolioOptimizer(constraints)
    res = optimizer.optimize(
        symbols=["INFY", "RELIANCE", "TCS"],
        expected_returns=exp_returns,
        cov_matrix=cov,
        method=OptimizationMethod.MAX_SHARPE,
    )

    assert res.is_feasible is True
    assert abs(res.cash_weight - 0.05) < 1e-4
    total_invested = sum(res.weights.values())
    assert abs(total_invested - 0.95) < 1e-4

    # Box constraint check
    for sym, w in res.weights.items():
        assert 0.0 <= w <= 0.50001, f"{sym} weight {w} violated box constraints"

    # Higher return asset (RELIANCE) should have significant allocation
    assert res.expected_sharpe_ratio > 0.0


def test_portfolio_optimizer_min_variance(synthetic_returns):
    exp_returns = synthetic_returns.mean().values * 252
    cov = compute_covariance_matrix(synthetic_returns, estimator=CovarianceEstimator.SAMPLE)

    optimizer = PortfolioOptimizer(OptimizationConstraints(cash_buffer_pct=0.05, max_weight=0.60))
    res_min_var = optimizer.optimize(
        symbols=["INFY", "RELIANCE", "TCS"],
        expected_returns=exp_returns,
        cov_matrix=cov,
        method=OptimizationMethod.MIN_VARIANCE,
    )
    res_eq = optimizer.optimize(
        symbols=["INFY", "RELIANCE", "TCS"],
        expected_returns=exp_returns,
        cov_matrix=cov,
        method=OptimizationMethod.EQUAL_WEIGHT,
    )

    # Minimum variance portfolio must have lower or equal volatility than equal weight
    assert res_min_var.expected_annual_volatility <= res_eq.expected_annual_volatility + 1e-4


def test_portfolio_optimizer_risk_parity(synthetic_returns):
    exp_returns = synthetic_returns.mean().values * 252
    cov = compute_covariance_matrix(synthetic_returns, estimator=CovarianceEstimator.LEDOIT_WOLF)

    optimizer = PortfolioOptimizer(OptimizationConstraints(cash_buffer_pct=0.05, max_weight=0.60))
    res = optimizer.optimize(
        symbols=["INFY", "RELIANCE", "TCS"],
        expected_returns=exp_returns,
        cov_matrix=cov,
        method=OptimizationMethod.RISK_PARITY,
    )

    # Risk contributions should all be non-zero and roughly equal
    rc_values = list(res.risk_contributions.values())
    assert all(rc > 0.0 for rc in rc_values)
    # Relative variance of risk contributions should be small
    rc_std = np.std(rc_values)
    rc_mean = np.mean(rc_values)
    assert rc_std / rc_mean < 0.25


def test_fractional_kelly_and_inverse_volatility(synthetic_returns):
    exp_returns = synthetic_returns.mean().values * 252
    cov = compute_covariance_matrix(synthetic_returns)

    optimizer = PortfolioOptimizer(OptimizationConstraints(cash_buffer_pct=0.05, max_weight=0.50))
    res_kelly = optimizer.optimize(
        symbols=["INFY", "RELIANCE", "TCS"],
        expected_returns=exp_returns,
        cov_matrix=cov,
        method=OptimizationMethod.FRACTIONAL_KELLY,
    )
    assert sum(res_kelly.weights.values()) > 0.90

    res_inv_vol = optimizer.optimize(
        symbols=["INFY", "RELIANCE", "TCS"],
        expected_returns=exp_returns,
        cov_matrix=cov,
        method=OptimizationMethod.INVERSE_VOLATILITY,
    )
    # INFY has lowest vol (0.012), so it should have the highest weight in inverse vol
    assert res_inv_vol.weights["INFY"] > res_inv_vol.weights["RELIANCE"]


def test_liquidity_capacity_and_impact():
    model = LiquidityCapacityModel(max_adtv_pct=0.02, impact_coefficient=0.10)

    # ADTV = INR 10,00,00,000 (10 Crore) -> 2% cap = INR 20,00,000 (20 Lakh)
    adtv = 100_000_000.0

    # 1. Normal order within capacity (15 Lakh <= 20 Lakh)
    audit_ok = model.evaluate_capacity("INFY", target_order_value=1_500_000.0, adtv_30d=adtv)
    assert audit_ok.is_capacity_exceeded is False
    assert audit_ok.scaled_order_value == 1_500_000.0
    assert audit_ok.estimated_impact_bps > 0.0

    # 2. Large order exceeding capacity (50 Lakh > 20 Lakh)
    audit_exceeded = model.evaluate_capacity("RELIANCE", target_order_value=5_000_000.0, adtv_30d=adtv)
    assert audit_exceeded.is_capacity_exceeded is True
    assert audit_exceeded.scaled_order_value == 2_000_000.0  # Scaled to 2% cap
    assert "Scaled down" in audit_exceeded.warning_message


def test_optimization_cli_dry_run_and_export(tmp_path):
    export_file = tmp_path / "allocation.json"
    code = run_optimization_cli([
        "--dry-run",
        "--symbols", "INFY,RELIANCE,TCS",
        "--method", "MAX_SHARPE",
        "--capital", "500000",
        "--export", str(export_file),
    ])
    assert code == 0
    assert export_file.exists()

    with open(export_file, "r", encoding="utf-8") as f:
        data = json.load(f)
    assert data["method"] == "MAX_SHARPE"
    assert "weights" in data
    assert "INFY" in data["weights"]
