"""Master quantitative portfolio optimization engine implementing pure NumPy mathematical allocations."""
from typing import Dict, List, Optional, Tuple
import numpy as np

from app.simulation.costs import IndianMarketCostModel
from .models import (
    OptimizationMethod,
    OptimizationConstraints,
    AllocationResult,
)


class PortfolioOptimizer:
    """Institutional portfolio optimizer with box constraints, risk parity, and Indian market friction models."""

    def __init__(self, constraints: Optional[OptimizationConstraints] = None):
        self.constraints = constraints or OptimizationConstraints()
        self.cost_model = IndianMarketCostModel()

    def optimize(
        self,
        symbols: List[str],
        expected_returns: np.ndarray,
        cov_matrix: np.ndarray,
        method: OptimizationMethod = OptimizationMethod.MAX_SHARPE,
        current_weights: Optional[Dict[str, float]] = None,
        total_capital: float = 1_000_000.0,
    ) -> AllocationResult:
        """Solves for optimal portfolio weights under institutional constraints.

        Args:
            symbols: List of asset ticker symbols.
            expected_returns: 1D array of expected annual returns for each asset.
            cov_matrix: (N, N) annualized covariance matrix.
            method: OptimizationMethod to solve for.
            current_weights: Existing portfolio weights by symbol (optional, for turnover calculation).
            total_capital: Current portfolio equity in INR.

        Returns:
            AllocationResult with final weights, risk metrics, and rebalancing instructions.
        """
        n = len(symbols)
        if n == 0:
            return AllocationResult(
                method=method,
                weights={},
                cash_weight=1.0,
                expected_annual_return=self.constraints.risk_free_rate,
                expected_annual_volatility=0.0,
                expected_sharpe_ratio=0.0,
                risk_contributions={},
                rebalancing_trades={},
                estimated_friction_cost=0.0,
                is_feasible=True,
                diagnostic_message="Empty symbol universe; 100% cash allocated.",
            )

        mu = np.asarray(expected_returns, dtype=float).flatten()
        cov = np.asarray(cov_matrix, dtype=float)

        target_invested = 1.0 - self.constraints.cash_buffer_pct
        max_w = min(self.constraints.max_weight, target_invested)
        min_w = max(self.constraints.min_weight, 0.0)

        # -------------------------------------------------------------
        # 1. Compute Base Unconstrained / Targeted Weights
        # -------------------------------------------------------------
        if method == OptimizationMethod.EQUAL_WEIGHT:
            w_raw = np.ones(n) / n

        elif method == OptimizationMethod.INVERSE_VOLATILITY:
            vols = np.sqrt(np.diag(cov))
            vols = np.maximum(vols, 1e-6)
            inv_vols = 1.0 / vols
            w_raw = inv_vols / inv_vols.sum()

        elif method == OptimizationMethod.MIN_VARIANCE:
            w_raw = self._solve_min_variance(cov, max_w, target_invested)

        elif method == OptimizationMethod.MAX_SHARPE:
            w_raw = self._solve_max_sharpe(mu, cov, self.constraints.risk_free_rate, max_w, target_invested)

        elif method == OptimizationMethod.RISK_PARITY:
            w_raw = self._solve_risk_parity(cov, max_w, target_invested)

        elif method == OptimizationMethod.FRACTIONAL_KELLY:
            w_raw = self._solve_fractional_kelly(mu, cov, self.constraints.risk_free_rate, max_w, target_invested)

        else:
            w_raw = np.ones(n) / n

        # -------------------------------------------------------------
        # 2. Project onto Institutional Constraints [min_w, max_w]
        # -------------------------------------------------------------
        w_final = self._project_box_constraints(w_raw, min_w, max_w, target_invested)

        # -------------------------------------------------------------
        # 3. Portfolio Risk and Return Diagnostics
        # -------------------------------------------------------------
        p_return = float(w_final @ mu + (1.0 - target_invested) * self.constraints.risk_free_rate)
        p_var = float(w_final @ cov @ w_final)
        p_vol = float(np.sqrt(max(p_var, 1e-12)))
        excess_return = p_return - self.constraints.risk_free_rate
        p_sharpe = float(excess_return / p_vol) if p_vol > 1e-6 else 0.0

        # Marginal Risk Contributions: RC_i = w_i * (cov @ w)_i / p_vol
        if p_vol > 1e-6:
            marginal_contrib = (cov @ w_final) / p_vol
            rc = w_final * marginal_contrib
        else:
            rc = np.zeros(n)

        # -------------------------------------------------------------
        # 4. Turnover & Indian Friction Cost Calculations
        # -------------------------------------------------------------
        weights_dict = {sym: float(w_final[i]) for i, sym in enumerate(symbols)}
        rc_dict = {sym: float(rc[i]) for i, sym in enumerate(symbols)}
        cash_weight = float(1.0 - np.sum(w_final))

        cur_w_arr = np.zeros(n)
        if current_weights:
            for i, sym in enumerate(symbols):
                cur_w_arr[i] = current_weights.get(sym, 0.0)

        trade_diff = w_final - cur_w_arr
        rebal_trades = {sym: float(trade_diff[i]) for i, sym in enumerate(symbols)}

        # Friction cost estimate: STT + Stamp Duty + Brokerage + Slippage
        total_trade_val = float(np.sum(np.abs(trade_diff)) * total_capital)
        # Approximate friction ~0.25% on traded capital in Indian equity delivery
        friction_cost = float(total_trade_val * 0.0025)

        return AllocationResult(
            method=method,
            weights=weights_dict,
            cash_weight=cash_weight,
            expected_annual_return=p_return,
            expected_annual_volatility=p_vol,
            expected_sharpe_ratio=p_sharpe,
            risk_contributions=rc_dict,
            rebalancing_trades=rebal_trades,
            estimated_friction_cost=friction_cost,
            is_feasible=True,
            diagnostic_message="Optimized allocation computed successfully.",
        )

    # -----------------------------------------------------------------
    # Internal Solvers in Pure NumPy
    # -----------------------------------------------------------------
    def _solve_min_variance(self, cov: np.ndarray, max_w: float, target_sum: float) -> np.ndarray:
        """Solves global minimum variance via inverted covariance and clipping."""
        try:
            inv_cov = np.linalg.pinv(cov)
            ones = np.ones(cov.shape[0])
            w = inv_cov @ ones
            w = np.maximum(w, 0.0)
            if w.sum() > 0:
                w /= w.sum()
            else:
                w = np.ones(len(w)) / len(w)
        except Exception:
            w = np.ones(cov.shape[0]) / cov.shape[0]
        return w * target_sum

    def _solve_max_sharpe(
        self,
        mu: np.ndarray,
        cov: np.ndarray,
        rf: float,
        max_w: float,
        target_sum: float,
    ) -> np.ndarray:
        """Solves tangency portfolio w ~ cov^-1 (mu - rf) with non-negative projection."""
        excess_mu = mu - rf
        # If all excess returns are negative or zero, fall back to min variance
        if np.all(excess_mu <= 0):
            return self._solve_min_variance(cov, max_w, target_sum)

        excess_mu = np.maximum(excess_mu, 0.0)
        try:
            inv_cov = np.linalg.pinv(cov)
            w = inv_cov @ excess_mu
            w = np.maximum(w, 0.0)
            if w.sum() > 0:
                w /= w.sum()
            else:
                w = np.ones(len(w)) / len(w)
        except Exception:
            w = np.ones(len(mu)) / len(mu)

        return w * target_sum

    def _solve_risk_parity(self, cov: np.ndarray, max_w: float, target_sum: float) -> np.ndarray:
        """Cyclical coordinate descent solving Equal Risk Contribution w_i (cov w)_i = const."""
        n = cov.shape[0]
        w = np.ones(n) / n
        target_rc = 1.0 / n

        # Iterative cyclic coordinate descent (Spinu, 2013)
        for _ in range(50):
            p_var = float(w @ cov @ w)
            if p_var <= 1e-12:
                break
            for i in range(n):
                # Solving: a * w_i^2 + b * w_i - c = 0
                cov_i = cov[i, :]
                a = cov[i, i]
                b = float(w @ cov_i) - a * w[i]
                c = target_rc * p_var
                disc = b**2 + 4.0 * a * c
                if disc >= 0 and a > 1e-12:
                    w[i] = (-b + np.sqrt(disc)) / (2.0 * a)
            w = np.maximum(w, 1e-8)
            w /= w.sum()

        return w * target_sum

    def _solve_fractional_kelly(
        self,
        mu: np.ndarray,
        cov: np.ndarray,
        rf: float,
        max_w: float,
        target_sum: float,
    ) -> np.ndarray:
        """Fractional Kelly allocator scaled by variance: f* = c * (mu - rf) / diag(cov)."""
        excess = mu - rf
        vols_sq = np.diag(cov)
        vols_sq = np.maximum(vols_sq, 1e-4)

        # Half-Kelly multiplier c = 0.5
        kelly_raw = 0.5 * (excess / vols_sq)
        kelly_raw = np.maximum(kelly_raw, 0.0)

        if kelly_raw.sum() > 0:
            w = kelly_raw / kelly_raw.sum()
        else:
            w = np.ones(len(mu)) / len(mu)

        return w * target_sum

    def _project_box_constraints(
        self,
        w_raw: np.ndarray,
        min_w: float,
        max_w: float,
        target_sum: float,
    ) -> np.ndarray:
        """Iteratively clips weights to [min_w, max_w] and renormalizes to target_sum."""
        w = np.copy(w_raw)
        n = len(w)
        if n == 0:
            return w

        # Clip and renormalize iteratively
        for _ in range(30):
            w = np.clip(w, min_w, max_w)
            current_sum = w.sum()
            if abs(current_sum - target_sum) < 1e-7 or current_sum <= 0:
                break
            # Scale non-boundary weights
            at_max = w >= max_w - 1e-6
            at_min = w <= min_w + 1e-6
            free_mask = ~(at_max | at_min)
            if not np.any(free_mask):
                break
            excess_needed = target_sum - current_sum
            free_sum = w[free_mask].sum()
            if free_sum > 0:
                w[free_mask] += excess_needed * (w[free_mask] / free_sum)
            else:
                w[free_mask] += excess_needed / np.sum(free_mask)

        # Final safety normalization
        s = w.sum()
        if s > 0:
            w = (w / s) * target_sum
        return w
