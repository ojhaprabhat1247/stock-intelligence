"""CLI tool for executing quantitative portfolio optimization and factor risk allocation."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import List, Optional
import numpy as np
import pandas as pd

from app.historical_data.store import ArchiveStore
from .covariance import compute_covariance_matrix
from .engine import PortfolioOptimizer
from .liquidity import LiquidityCapacityModel
from .models import (
    OptimizationMethod,
    OptimizationConstraints,
    CovarianceEstimator,
    AllocationResult,
)


def run_optimization_cli(args_list: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.optimization.cli",
        description="Institutional Factor Portfolio Optimizer & Liquidity Allocation Engine.",
    )
    parser.add_argument("--symbols", type=str, default="INFY,RELIANCE,TCS", help="Symbols to optimize")
    parser.add_argument(
        "--method",
        type=str,
        default="MAX_SHARPE",
        choices=[m.value for m in OptimizationMethod],
        help="Optimization allocation method",
    )
    parser.add_argument(
        "--estimator",
        type=str,
        default="LEDOIT_WOLF",
        choices=[e.value for e in CovarianceEstimator],
        help="Covariance shrinkage estimator",
    )
    parser.add_argument("--capital", type=float, default=1_000_000.0, help="Total portfolio equity in INR")
    parser.add_argument("--cash-buffer", type=float, default=0.05, help="Mandatory cash buffer percentage")
    parser.add_argument("--max-weight", type=float, default=0.25, help="Maximum single-stock concentration cap")
    parser.add_argument("--archive", type=Path, default=Path("storage/historical_archive"), help="Archive path")
    parser.add_argument("--export", type=Path, default=None, help="Export allocation JSON path")
    parser.add_argument("--dry-run", action="store_true", help="Run with synthetic historical samples")

    args = parser.parse_args(args_list)

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    method = OptimizationMethod(args.method)
    estimator = CovarianceEstimator(args.estimator)

    constraints = OptimizationConstraints(
        cash_buffer_pct=args.cash_buffer,
        max_weight=args.max_weight,
    )
    optimizer = PortfolioOptimizer(constraints=constraints)

    # -------------------------------------------------------------
    # 1. Fetch / Generate Returns Data
    # -------------------------------------------------------------
    returns_dict = {}
    if args.dry_run or not args.archive.exists():
        # Deterministic synthetic multi-asset returns
        np.random.seed(42)
        dates = pd.bdate_range("2026-01-01", periods=60)
        for sym in symbols:
            drift = 0.0005 if "INFY" in sym else (0.0007 if "RELIANCE" in sym else 0.0004)
            ret = np.random.normal(drift, 0.015, len(dates))
            returns_dict[sym] = pd.Series(ret, index=dates)
    else:
        store = ArchiveStore(args.archive)
        for sym in symbols:
            records = store.read_records(sym)
            if records and len(records) >= 5:
                closes = [r.payload.get("close", 100.0) for r in records]
                s = pd.Series(closes).pct_change().dropna()
                if not s.empty:
                    returns_dict[sym] = s
            if sym not in returns_dict:
                # Fallback synthetic for any missing archive symbol
                ret = np.random.normal(0.0005, 0.015, 60)
                returns_dict[sym] = pd.Series(ret)

    returns_df = pd.DataFrame(returns_dict).dropna()
    if returns_df.empty:
        print("[ERROR] Insufficient returns data to perform optimization.")
        return 1

    # Annualized expected returns and covariance
    exp_returns = returns_df.mean().values * 252
    cov = compute_covariance_matrix(returns_df, estimator=estimator, annualize=True)

    # -------------------------------------------------------------
    # 2. Run Optimization
    # -------------------------------------------------------------
    res = optimizer.optimize(
        symbols=list(returns_df.columns),
        expected_returns=exp_returns,
        cov_matrix=cov,
        method=method,
        total_capital=args.capital,
    )

    # -------------------------------------------------------------
    # 3. Print Results
    # -------------------------------------------------------------
    print("=" * 75)
    print("INSTITUTIONAL FACTOR PORTFOLIO ALLOCATION & RISK BUDGETING")
    print("=" * 75)
    print(f"Optimization Method : {res.method.value}")
    print(f"Covariance Matrix   : {estimator.value} Shrinkage (Annualized 252 days)")
    print(f"Total Capital       : INR {args.capital:,.2f}")
    print(f"Cash Buffer Policy  : {args.cash_buffer * 100:.1f}% (INR {args.capital * res.cash_weight:,.2f})")
    print("-" * 75)
    print(f"{'SYMBOL':<12} {'WEIGHT %':>10} {'CAPITAL (INR)':>16} {'EXP RETURN':>14} {'RISK CONTRIB %':>18}")
    print("-" * 75)

    for i, sym in enumerate(returns_df.columns):
        w = res.weights.get(sym, 0.0)
        alloc_inr = w * args.capital
        exp_ret = exp_returns[i] * 100
        rc = res.risk_contributions.get(sym, 0.0) * 100
        print(f"{sym:<12} {w * 100:>9.2f}% {alloc_inr:>16,.2f} {exp_ret:>13.2f}% {rc:>17.2f}%")

    print("-" * 75)
    print(f"{'CASH BUFFER':<12} {res.cash_weight * 100:>9.2f}% {args.capital * res.cash_weight:>16,.2f} {'6.50% (G-Sec)':>14} {'0.00%':>18}")
    print("=" * 75)
    print("PORTFOLIO FACTOR RISK METRICS:")
    print(f"Expected Annual Return     : {res.expected_annual_return * 100:+.2f}%")
    print(f"Expected Annual Volatility : {res.expected_annual_volatility * 100:.2f}%")
    print(f"Expected Sharpe Ratio      : {res.expected_sharpe_ratio:.2f}")
    print(f"Estimated Rebalance Cost   : INR {res.estimated_friction_cost:,.2f}")
    print("=" * 75)

    if args.export:
        args.export.parent.mkdir(parents=True, exist_ok=True)
        with open(args.export, "w", encoding="utf-8") as f:
            json.dump(res.to_dict(), f, indent=2)
        print(f"[SUCCESS] Exported allocation result to: {args.export}")

    return 0


if __name__ == "__main__":
    sys.exit(run_optimization_cli())
