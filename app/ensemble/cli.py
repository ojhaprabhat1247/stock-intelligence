"""CLI tool for multi-factor alpha signal ensemble evaluation and regime analysis."""
import argparse
import json
from pathlib import Path
import sys
from typing import List, Optional
import numpy as np
import pandas as pd

from .engine import AlphaEnsembleEngine
from .models import (
    AlphaSource,
    MarketRegime,
    FactorSignal,
    EnsembleDecision,
)


def run_ensemble_cli(args_list: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.ensemble.cli",
        description="Multi-Horizon Alpha Ensemble & Dynamic Bayesian Signal Aggregator.",
    )
    parser.add_argument("--symbols", type=str, default="INFY,RELIANCE,TCS", help="Symbols to evaluate")
    parser.add_argument(
        "--regime",
        type=str,
        default=None,
        choices=[r.value for r in MarketRegime],
        help="Explicit market regime override",
    )
    parser.add_argument("--export", type=Path, default=None, help="Export JSON path")
    parser.add_argument("--dry-run", action="store_true", help="Generate synthetic multi-factor inputs")

    args = parser.parse_args(args_list)

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    explicit_regime = MarketRegime(args.regime) if args.regime else None
    engine = AlphaEnsembleEngine()

    print("=" * 80)
    print("MULTI-HORIZON ALPHA ENSEMBLE & DYNAMIC FACTOR ATTRIBUTION")
    print("=" * 80)
    if explicit_regime:
        print(f"Market Regime Override : {explicit_regime.value}")
    else:
        print("Market Regime Detection: AUTOMATIC (Macro Trend & Realized Volatility)")
    print("-" * 80)
    print(f"{'SYMBOL':<10} {'ACTION':<8} {'SCORE':>8} {'CONVICTION':>12} {'TECH':>8} {'FCST':>8} {'VAL':>8} {'CAT':>8} {'SL %':>6} {'TP %':>6}")
    print("-" * 80)

    decisions = []
    np.random.seed(42)

    for sym in symbols:
        # Generate multi-factor signals (synthetic or derived)
        tech_dir = 0.6 if "RELIANCE" in sym else (0.2 if "TCS" in sym else -0.4)
        fcst_dir = 0.7 if "RELIANCE" in sym else (0.5 if "TCS" in sym else -0.3)
        val_dir = 0.3 if "INFY" in sym else 0.4
        cat_dir = 0.5 if "TCS" in sym else 0.1

        signals = [
            FactorSignal(
                source=AlphaSource.TECHNICAL_MOMENTUM,
                direction=tech_dir,
                confidence=0.80,
                horizon_sessions=5,
                rationale="EMA cross and RSI momentum",
            ),
            FactorSignal(
                source=AlphaSource.MULTI_HORIZON_FORECAST,
                direction=fcst_dir,
                confidence=0.85,
                horizon_sessions=5,
                rationale="Calibrated logistic model probability spread",
            ),
            FactorSignal(
                source=AlphaSource.FUNDAMENTAL_VALUATION,
                direction=val_dir,
                confidence=0.70,
                horizon_sessions=21,
                rationale="EPV margin of safety discount",
            ),
            FactorSignal(
                source=AlphaSource.CATALYST_EVENT,
                direction=cat_dir,
                confidence=0.60,
                horizon_sessions=5,
                rationale="NSE circular corporate action confirmation",
            ),
        ]

        dec = engine.evaluate(symbol=sym, signals=signals, explicit_regime=explicit_regime)
        decisions.append(dec)

        attr = dec.factor_attribution
        t_attr = attr.get(AlphaSource.TECHNICAL_MOMENTUM.value, 0.0)
        f_attr = attr.get(AlphaSource.MULTI_HORIZON_FORECAST.value, 0.0)
        v_attr = attr.get(AlphaSource.FUNDAMENTAL_VALUATION.value, 0.0)
        c_attr = attr.get(AlphaSource.CATALYST_EVENT.value, 0.0)

        print(
            f"{sym:<10} {dec.action:<8} {dec.composite_score:>+7.2f} {dec.conviction * 100:>11.1f}% "
            f"{t_attr:>+7.2f} {f_attr:>+7.2f} {v_attr:>+7.2f} {c_attr:>+7.2f} "
            f"{dec.stop_loss_pct * 100:>5.1f}% {dec.take_profit_pct * 100:>5.1f}%"
        )

    print("=" * 80)

    if args.export:
        args.export.parent.mkdir(parents=True, exist_ok=True)
        with open(args.export, "w", encoding="utf-8") as f:
            json.dump([d.to_dict() for d in decisions], f, indent=2)
        print(f"[SUCCESS] Exported ensemble decisions to: {args.export}")

    return 0


if __name__ == "__main__":
    sys.exit(run_ensemble_cli())
