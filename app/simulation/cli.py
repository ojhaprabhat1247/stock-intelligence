"""CLI tool to execute quantitative strategy simulations on Indian market historical data."""
import argparse
import json
from pathlib import Path
import sys
import pandas as pd

from .costs import IndianMarketCostModel
from .engine import SimulationEngine
from .strategy import StrategyPolicy, SizingModel


def run_simulation_cli(args_list: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.simulation.cli",
        description="Run quantitative strategy portfolio simulation on Indian equities.",
    )
    parser.add_argument("--capital", type=float, default=1_000_000.0, help="Initial capital in INR (default: 10,00,000)")
    parser.add_argument("--policy-name", type=str, default="CONVICTION_MOMENTUM_V1", help="Policy identifier")
    parser.add_argument(
        "--sizing",
        choices=["EQUAL_WEIGHT", "CONVICTION_SCALED", "VOLATILITY_INVERSE"],
        default="CONVICTION_SCALED",
        help="Position sizing model",
    )
    parser.add_argument("--min-prob-up", type=float, default=0.50, help="Minimum p_up to trigger BUY (default: 0.50)")
    parser.add_argument("--min-conviction", type=float, default=0.15, help="Minimum (p_up - p_down) to trigger BUY (default: 0.15)")
    parser.add_argument("--stop-loss", type=float, default=0.03, help="Default stop loss fraction (default: 0.03 = 3%)")
    parser.add_argument("--take-profit", type=float, default=0.06, help="Default take profit fraction (default: 0.06 = 6%)")
    parser.add_argument("--horizon", type=int, default=5, help="Holding horizon in trading sessions (default: 5)")
    parser.add_argument("--slippage-bps", type=float, default=5.0, help="Slippage in basis points (default: 5.0 bps)")
    parser.add_argument("--archive", type=Path, help="Path to MarketArchive directory (e.g. storage/historical_archive)")
    parser.add_argument("--symbols", type=str, help="Comma-separated symbols to simulate from archive")
    parser.add_argument("--predictions", type=Path, help="JSON file containing predictions by session date")
    parser.add_argument("--bars-dir", type=Path, help="Directory containing CSV/JSON bar data per symbol")
    parser.add_argument("--output-json", type=Path, help="Path to export simulation metrics JSON")
    parser.add_argument("--export-trades", type=Path, help="Path to export closed trades CSV")
    parser.add_argument("--export-equity", type=Path, help="Path to export daily equity curve CSV")

    args = parser.parse_args(args_list)

    policy = StrategyPolicy(
        name=args.policy_name,
        sizing_model=SizingModel(args.sizing),
        min_probability_up=args.min_prob_up,
        min_conviction=args.min_conviction,
        default_stop_loss_pct=args.stop_loss,
        default_take_profit_pct=args.take_profit,
        target_horizon_sessions=args.horizon,
    )

    cost_model = IndianMarketCostModel(slippage_bps=args.slippage_bps)
    engine = SimulationEngine(policy=policy, cost_model=cost_model, initial_capital=args.capital)

    # Load bars
    daily_bars: dict[str, pd.DataFrame] = {}
    if args.archive and args.archive.exists():
        from app.historical_data.store import ArchiveStore
        from app.historical_data.market_archive import MarketArchive
        store = ArchiveStore(args.archive)
        market = MarketArchive(store)
        sym_list = [s.strip().upper() for s in args.symbols.split(",")] if args.symbols else ["INFY", "RELIANCE", "TCS"]
        for sym in sym_list:
            records = market.versions(sym)
            if records:
                rows = [
                    {
                        "date": pd.Timestamp(r.event_time),
                        "Open": r.open,
                        "High": r.high,
                        "Low": r.low,
                        "Close": r.close,
                        "Volume": r.volume,
                    }
                    for r in records
                ]
                df = pd.DataFrame(rows).set_index("date").sort_index()
                daily_bars[sym] = df

    if args.bars_dir and args.bars_dir.exists():
        for f in args.bars_dir.glob("*.csv"):
            sym = f.stem.upper()
            df = pd.read_csv(f, parse_dates=True, index_col=0)
            daily_bars[sym] = df
        for f in args.bars_dir.glob("*.json"):
            sym = f.stem.upper()
            df = pd.read_json(f)
            if "at" in df.columns:
                df.index = pd.to_datetime(df.pop("at"))
            daily_bars[sym] = df

    # Load predictions
    predictions: dict[str, dict] = {}
    if args.predictions and args.predictions.exists():
        predictions = json.loads(args.predictions.read_text(encoding="utf-8"))

    if not daily_bars:
        print("[INFO] No external bar directory supplied. Generating synthetic test simulation.", file=sys.stderr)
        # Synthetic fixture for demonstration/dry-run
        import numpy as np
        dates = pd.bdate_range("2026-01-01", periods=60)
        p = 100.0 + np.cumsum(np.random.normal(0.2, 1.0, 60))
        df_test = pd.DataFrame(
            {"Open": p - 0.2, "High": p + 1.5, "Low": p - 1.5, "Close": p, "Volume": 10000.0},
            index=dates,
        )
        daily_bars["TEST_EQUITY"] = df_test
        for i, dt in enumerate(dates[:50]):
            d_str = dt.strftime("%Y-%m-%d")
            # Periodically issue high-conviction buy signal
            if i % 7 == 0:
                predictions[d_str] = {"TEST_EQUITY": {"p_up": 0.65, "p_down": 0.15}}
            elif i % 7 == 4:
                predictions[d_str] = {"TEST_EQUITY": {"p_up": 0.20, "p_down": 0.60}}

    result = engine.run(daily_bars=daily_bars, predictions_by_date=predictions)

    print(result.summary_table())

    if args.output_json:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        out_data = {
            "policy": policy.name,
            "metrics": result.metrics.to_dict(),
            "trades_count": len(result.trades),
            "sessions_count": len(result.equity_curve),
        }
        args.output_json.write_text(json.dumps(out_data, indent=2), encoding="utf-8")
        print(f"Metrics saved to {args.output_json}")

    if args.export_trades:
        args.export_trades.parent.mkdir(parents=True, exist_ok=True)
        trades_df = pd.DataFrame([t.to_dict() for t in result.trades])
        trades_df.to_csv(args.export_trades, index=False)
        print(f"Trades saved to {args.export_trades}")

    if args.export_equity:
        args.export_equity.parent.mkdir(parents=True, exist_ok=True)
        equity_df = pd.DataFrame([e.to_dict() for e in result.equity_curve])
        equity_df.to_csv(args.export_equity, index=False)
        print(f"Equity curve saved to {args.export_equity}")

    return 0


if __name__ == "__main__":
    sys.exit(run_simulation_cli())
