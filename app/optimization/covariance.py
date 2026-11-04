"""Pure NumPy & Pandas covariance matrix estimation including EWMA and Ledoit-Wolf shrinkage."""
from typing import Optional
import numpy as np
import pandas as pd

from .models import CovarianceEstimator


def compute_covariance_matrix(
    returns_df: pd.DataFrame,
    estimator: CovarianceEstimator = CovarianceEstimator.LEDOIT_WOLF,
    decay_lambda: float = 0.94,
    annualize: bool = True,
    trading_days_per_year: int = 252,
) -> np.ndarray:
    """Computes a robust covariance matrix for a multi-asset returns dataframe.

    Args:
        returns_df: DataFrame of periodic asset returns (rows=sessions, cols=symbols).
        estimator: CovarianceEstimator strategy (SAMPLE, EXPONENTIALLY_WEIGHTED, LEDOIT_WOLF).
        decay_lambda: Decay parameter for EWMA (default 0.94).
        annualize: Whether to scale covariance to annual horizon (252 sessions).
        trading_days_per_year: Default 252 for NSE.

    Returns:
        (N, N) symmetric positive-definite covariance matrix.
    """
    clean_df = returns_df.dropna()
    t_obs, n_assets = clean_df.shape
    if n_assets == 0:
        return np.zeros((0, 0))
    if t_obs < 2:
        # Fallback to diagonal identity variance if insufficient history
        scale = trading_days_per_year if annualize else 1.0
        return np.eye(n_assets) * 0.04 * scale

    X = clean_df.values  # (T, N)

    if estimator == CovarianceEstimator.SAMPLE:
        cov = np.cov(X, rowvar=False)
        if cov.ndim == 0:
            cov = np.array([[cov]])
    elif estimator == CovarianceEstimator.EXPONENTIALLY_WEIGHTED:
        # Exponential weights w_t = (1 - lambda) * lambda^(T - 1 - t)
        weights = (1.0 - decay_lambda) * (decay_lambda ** np.arange(t_obs - 1, -1, -1))
        weights /= weights.sum()
        # Weighted mean
        mean = np.sum(X * weights[:, None], axis=0)
        X_centered = X - mean
        cov = (X_centered.T * weights) @ X_centered
    elif estimator == CovarianceEstimator.LEDOIT_WOLF:
        cov = _ledoit_wolf_shrinkage(X)
    else:
        cov = np.cov(X, rowvar=False)

    # Ensure 2D
    if cov.ndim == 0:
        cov = np.array([[cov]])

    # Annualize if requested
    if annualize:
        cov = cov * trading_days_per_year

    # Ensure strictly symmetric and positive semi-definite (eigenvalue floor)
    cov = 0.5 * (cov + cov.T)
    eigvals, eigvecs = np.linalg.eigh(cov)
    eigvals = np.maximum(eigvals, 1e-6)
    cov = eigvecs @ np.diag(eigvals) @ eigvecs.T

    return cov


def _ledoit_wolf_shrinkage(X: np.ndarray) -> np.ndarray:
    """Analytical Ledoit-Wolf (2004) constant correlation shrinkage in pure NumPy."""
    t_obs, n_assets = X.shape
    if n_assets == 1:
        return np.cov(X, rowvar=False).reshape((1, 1))

    # De-mean
    mean = np.mean(X, axis=0)
    X_c = X - mean

    # Sample covariance S
    sample_cov = (X_c.T @ X_c) / (t_obs - 1)

    # Sample standard deviations and correlation matrix R
    std = np.sqrt(np.diag(sample_cov))
    std = np.maximum(std, 1e-8)
    corr = sample_cov / np.outer(std, std)
    np.fill_diagonal(corr, 1.0)

    # Constant correlation target F
    # Average correlation r_bar across off-diagonal elements
    off_diag_mask = ~np.eye(n_assets, dtype=bool)
    r_bar = np.mean(corr[off_diag_mask]) if n_assets > 1 else 0.0

    target = r_bar * np.outer(std, std)
    np.fill_diagonal(target, np.diag(sample_cov))

    # Analytical optimal shrinkage intensity calculation
    # pi_mat: asymptotic variance of sample covariance
    # pi_hat = sum_ij pi_hat_ij
    X_sq = X_c**2
    pi_mat = (X_sq.T @ X_sq) / t_obs - sample_cov**2
    pi_hat = np.sum(pi_mat)

    # gamma_hat: squared Frobenius norm of (S - F)
    gamma_hat = np.sum((sample_cov - target) ** 2)

    # rho_mat: asymptotic covariance between sample covariance and target
    # rho_hat = sum_ij rho_hat_ij
    rho_mat = np.zeros((n_assets, n_assets))
    for i in range(n_assets):
        for j in range(n_assets):
            if i == j:
                rho_mat[i, j] = pi_mat[i, j]
            else:
                theta_ii_ij = (X_c[:, i] ** 3 * X_c[:, j]).mean() - sample_cov[i, i] * sample_cov[i, j]
                theta_jj_ij = (X_c[:, j] ** 3 * X_c[:, i]).mean() - sample_cov[j, j] * sample_cov[i, j]
                rho_mat[i, j] = (r_bar / 2.0) * (std[j] / std[i] * theta_ii_ij + std[i] / std[j] * theta_jj_ij)

    rho_hat = np.sum(rho_mat)

    # Optimal shrinkage intensity delta
    kappa = (pi_hat - rho_hat) / gamma_hat if gamma_hat > 1e-12 else 0.0
    delta = np.clip(kappa / t_obs, 0.0, 1.0)

    # Shrunk covariance matrix
    shrunk_cov = (1.0 - delta) * sample_cov + delta * target
    return shrunk_cov
