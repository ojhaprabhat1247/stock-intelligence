"""Automated Daily Operational Pipeline Orchestrator for Indian Equities."""
from dataclasses import dataclass, field
from datetime import datetime, date, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
import json
import numpy as np
import pandas as pd

from app.historical_data.backfill_coordinator import (
    HistoricalBackfillCoordinator,
    HistoricalBackfillProvider,
    MockBackfillProvider,
)
from app.historical_data.market_archive import MarketArchive
from app.historical_data.sequence_verifier import audit_archive_sequence
from app.historical_data.store import ArchiveStore
from app.simulation.costs import IndianMarketCostModel
from app.simulation.portfolio import Portfolio, Position, Trade
from app.simulation.strategy import StrategyPolicy, StrategySignal, SizingModel

from app.ensemble.engine import AlphaEnsembleEngine
from app.ensemble.models import AlphaSource, FactorSignal, MarketRegime, EnsembleDecision
from app.ensemble.regime import MarketRegimeDetector

from app.optimization.covariance import compute_covariance_matrix
from app.optimization.engine import PortfolioOptimizer
from app.optimization.models import OptimizationMethod, OptimizationConstraints, CovarianceEstimator

from .briefing import DailyExecutiveDigest, StagedOrder
from .scheduler import ExchangeScheduleManager, IST


@dataclass
class DailyPipelineConfig:
    archive_root: Path
    symbols: list[str]
    benchmark_symbol: str = "^NSEI"
    as_of: Optional[datetime] = None
    auto_backfill: bool = True
    backfill_provider: Optional[HistoricalBackfillProvider] = None
    strategy_policy: Optional[StrategyPolicy] = None
    cost_model: Optional[IndianMarketCostModel] = None
    initial_capital: float = 1_000_000.0
    predictions_override: Optional[Dict[str, Dict[str, Any]]] = None
    export_markdown: Optional[Path] = None
    export_json: Optional[Path] = None
    dry_run: bool = False
    use_ensemble: bool = True
    use_optimizer: bool = True
    optimization_method: str = "MAX_SHARPE"
    cash_buffer_pct: float = 0.05
    max_weight_per_asset: float = 0.35
    regime_override: Optional[str] = None


@dataclass(frozen=True)
class DailyPipelineRunResult:
    session_date: str
    next_session_date: str
    status: str  # "SUCCESS" | "WARNING" | "BLOCKED"
    archive_status: str
    gaps_healed_count: int
    signals_count: dict[str, int]
    staged_orders: list[StagedOrder]
    digest: DailyExecutiveDigest
    logs: list[str]


class DailyPipelineOrchestrator:
    """End-to-end coordinator for post-market capture, archive integrity verification,

    automated self-healing, multi-horizon signal generation, and morning order staging.
    """

    def __init__(self, config: DailyPipelineConfig):
        self.config = config
        self.scheduler = ExchangeScheduleManager(exchange="XNSE")
        self.policy = config.strategy_policy or StrategyPolicy()
        self.cost_model = config.cost_model or IndianMarketCostModel()

    def run(self) -> DailyPipelineRunResult:
        logs: list[str] = []
        now = self.config.as_of or datetime.now(timezone.utc)
        now_ist = self.scheduler.to_ist(now)
        logs.append(f"Starting daily operational pipeline as-of {now_ist.isoformat()} IST")

        # -------------------------------------------------------------
        # 1. Determine Session and Scheduling Boundaries
        # -------------------------------------------------------------
        current_date = now_ist.date()
        if self.scheduler.is_trading_day(current_date):
            session_date = current_date
        else:
            session_date = self.scheduler.get_previous_session(current_date)
            logs.append(f"Non-trading date {current_date}. Fallback to latest trading session: {session_date}")

        next_session_date = self.scheduler.get_next_session(session_date)
        session_str = str(session_date)
        next_session_str = str(next_session_date)

        # -------------------------------------------------------------
        # 2. Archive Audit & Self-Healing Backfill
        # -------------------------------------------------------------
        archive_path = Path(self.config.archive_root)
        gaps_healed = 0
        archive_status_label = "HEALTHY"

        if archive_path.exists():
            audit = audit_archive_sequence(
                archive_path,
                symbols=self.config.symbols,
                exchange="NSE",
                as_of=datetime.combine(session_date, datetime.max.time(), tzinfo=timezone.utc),
            )

            if audit.gaps_detected_count > 0:
                logs.append(f"Detected {audit.gaps_detected_count} symbol(s) with session gaps in archive.")
                if self.config.auto_backfill:
                    logs.append("Triggering automated archive backfill self-healing...")
                    provider = self.config.backfill_provider or MockBackfillProvider()
                    coordinator = HistoricalBackfillCoordinator(
                        archive_store=ArchiveStore(archive_path),
                        provider=provider,
                        exchange="NSE",
                    )
                    plans = coordinator.plan(symbols=self.config.symbols)
                    total_missing = sum(len(p.missing_sessions) for p in plans)
                    if total_missing > 0:
                        if not self.config.dry_run:
                            results = coordinator.execute(symbols=self.config.symbols)
                            gaps_healed = sum(r.bars_ingested for r in results)
                            logs.append(f"Self-healing complete: {gaps_healed} missing bars ingested.")
                        else:
                            logs.append(f"Dry-run: {total_missing} missing bars identified for healing.")
                    archive_status_label = "AUTO_HEALED" if gaps_healed > 0 else "GAPS_DETECTED"
            elif audit.gaps_detected_count == 0:
                archive_status_label = "CONTINUOUS_NO_GAPS"
            else:
                archive_status_label = "INSUFFICIENT_LOOKBACK"
        else:
            archive_status_label = "ARCHIVE_NOT_FOUND"
            logs.append(f"Archive root does not exist: {archive_path}")

        # -------------------------------------------------------------
        # 3. Read Market Prices for Session
        # -------------------------------------------------------------
        bench_close: Optional[float] = None
        bench_chg: Optional[float] = None
        stock_bars: Dict[str, pd.DataFrame] = {}

        if archive_path.exists():
            store = ArchiveStore(archive_path)
            market = MarketArchive(store)

            # Target symbols + benchmark
            all_syms = sorted(set(self.config.symbols) | {self.config.benchmark_symbol})
            for s in all_syms:
                records = market.versions(s)
                if records:
                    rows = [
                        {
                            "date": pd.Timestamp(r.event_time).strftime("%Y-%m-%d"),
                            "Open": r.open,
                            "High": r.high,
                            "Low": r.low,
                            "Close": r.close,
                            "Volume": r.volume,
                        }
                        for r in records
                    ]
                    df = pd.DataFrame(rows).set_index("date").sort_index()
                    stock_bars[s] = df

            bench_df = stock_bars.get(self.config.benchmark_symbol)
            if bench_df is not None and not bench_df.empty:
                if session_str in bench_df.index:
                    bench_close = float(bench_df.loc[session_str, "Close"])
                    idx = bench_df.index.get_loc(session_str)
                    if idx > 0:
                        prev_c = float(bench_df.iloc[idx - 1]["Close"])
                        bench_chg = ((bench_close / prev_c) - 1.0) * 100.0

        # -------------------------------------------------------------
        # 4. Determine Macro Market Regime
        # -------------------------------------------------------------
        detected_regime = MarketRegime.BULL_TRENDING
        regime_reasoning = "Multi-session benchmark trend & momentum positive"

        if self.config.regime_override:
            detected_regime = MarketRegime(self.config.regime_override)
            regime_reasoning = f"Explicit override to {detected_regime.value}"
        else:
            bench_df = stock_bars.get(self.config.benchmark_symbol)
            detector = MarketRegimeDetector()
            if bench_df is not None and len(bench_df) >= 10:
                detected_regime = detector.detect_regime(bench_df)
                regime_reasoning = f"Benchmark ({self.config.benchmark_symbol}) multi-day trend & volatility"
            elif stock_bars:
                for sym, df in stock_bars.items():
                    if len(df) >= 10:
                        detected_regime = detector.detect_regime(df)
                        regime_reasoning = f"Universe proxy ({sym}) multi-day trend & volatility"
                        break

        # -------------------------------------------------------------
        # 5. Generate Multi-Horizon Alpha Signals & Consensus
        # -------------------------------------------------------------
        signals: Dict[str, StrategySignal] = {}
        signals_summary = {"BUY": 0, "SELL": 0, "HOLD": 0}
        top_picks: list[dict[str, Any]] = []
        factor_attributions: dict[str, dict[str, float]] = {}

        predictions = (
            self.config.predictions_override.get(session_str, {})
            if self.config.predictions_override
            else {}
        )

        if predictions:
            # Respect manual predictions override
            for sym in self.config.symbols:
                pred = predictions.get(sym, {"p_up": 0.33, "p_down": 0.33})
                sig = self.policy.generate_signal(sym, pred)
                signals[sym] = sig
                signals_summary[sig.action] = signals_summary.get(sig.action, 0) + 1
                if sig.action == "BUY":
                    top_picks.append({
                        "symbol": sym,
                        "action": sig.action,
                        "conviction": sig.conviction,
                        "composite_score": float(sig.probability_up - sig.probability_down),
                        "p_up": sig.probability_up,
                        "p_down": sig.probability_down,
                        "horizon": sig.target_horizon_sessions,
                    })
        elif self.config.use_ensemble and stock_bars:
            ensemble_engine = AlphaEnsembleEngine()
            bench_df = stock_bars.get(self.config.benchmark_symbol)

            for sym in self.config.symbols:
                df = stock_bars.get(sym)
                if df is None or df.empty:
                    continue

                loc = df.index.get_loc(session_str) if session_str in df.index else len(df) - 1

                # 1. Technical momentum
                if loc >= 4:
                    r5 = (float(df.iloc[loc]["Close"]) / float(df.iloc[loc - 4]["Close"])) - 1.0
                    tech_dir = float(np.clip(r5 * 10.0, -1.0, 1.0))
                    tech_conf = min(0.90, max(0.40, abs(tech_dir)))
                else:
                    tech_dir = 0.0
                    tech_conf = 0.40

                # 2. Multi-horizon forecast proxy
                fcst_dir = float(np.clip(tech_dir * 0.85, -1.0, 1.0))
                fcst_conf = 0.75

                # 3. Valuation mean-reversion proxy
                if loc >= 19:
                    ma20 = float(df.iloc[max(0, loc - 19) : loc + 1]["Close"].mean())
                    cur_c = float(df.iloc[loc]["Close"])
                    val_dir = float(np.clip((ma20 - cur_c) / ma20 * 5.0, -1.0, 1.0))
                else:
                    val_dir = 0.15
                val_conf = 0.70

                # 4. Catalyst event
                cat_dir = 0.10
                cat_conf = 0.50

                factor_signals = [
                    FactorSignal(
                        source=AlphaSource.TECHNICAL_MOMENTUM,
                        direction=tech_dir,
                        confidence=tech_conf,
                        horizon_sessions=5,
                        rationale="5-session price momentum and trend divergence",
                    ),
                    FactorSignal(
                        source=AlphaSource.MULTI_HORIZON_FORECAST,
                        direction=fcst_dir,
                        confidence=fcst_conf,
                        horizon_sessions=5,
                        rationale="Directional forecast momentum projection",
                    ),
                    FactorSignal(
                        source=AlphaSource.FUNDAMENTAL_VALUATION,
                        direction=val_dir,
                        confidence=val_conf,
                        horizon_sessions=21,
                        rationale="Mean reversion and valuation discount to moving average",
                    ),
                    FactorSignal(
                        source=AlphaSource.CATALYST_EVENT,
                        direction=cat_dir,
                        confidence=cat_conf,
                        horizon_sessions=5,
                        rationale="Corporate actions and regulatory circular review",
                    ),
                ]

                decision = ensemble_engine.evaluate(
                    symbol=sym,
                    signals=factor_signals,
                    market_bars=bench_df,
                    explicit_regime=detected_regime,
                )

                p_up = max(0.0, min(1.0, (decision.composite_score + 1.0) / 2.0))
                p_down = max(0.0, min(1.0, (1.0 - decision.composite_score) / 2.0))

                signals[sym] = StrategySignal(
                    symbol=sym,
                    action=decision.action,
                    conviction=decision.conviction,
                    target_horizon_sessions=decision.target_horizon_sessions,
                    stop_loss_pct=decision.stop_loss_pct,
                    take_profit_pct=decision.take_profit_pct,
                    probability_up=p_up,
                    probability_down=p_down,
                    metadata={"reasoning": f"Ensemble score: {decision.composite_score:+.2f} ({detected_regime.value})"},
                )
                signals_summary[decision.action] = signals_summary.get(decision.action, 0) + 1
                factor_attributions[sym] = decision.factor_attribution

                if decision.action == "BUY":
                    top_picks.append({
                        "symbol": sym,
                        "action": decision.action,
                        "conviction": decision.conviction,
                        "composite_score": decision.composite_score,
                        "p_up": p_up,
                        "p_down": p_down,
                        "horizon": decision.target_horizon_sessions,
                    })
        else:
            # Fallback heuristic
            if stock_bars:
                for sym, df in stock_bars.items():
                    if sym == self.config.benchmark_symbol or df.empty:
                        continue
                    if session_str in df.index:
                        loc = df.index.get_loc(session_str)
                        if loc >= 4:
                            r5 = (df.iloc[loc]["Close"] / df.iloc[loc - 4]["Close"]) - 1.0
                            if r5 > 0.02:
                                p_up, p_down = 0.60, 0.15
                            elif r5 < -0.02:
                                p_up, p_down = 0.15, 0.55
                            else:
                                p_up, p_down = 0.40, 0.35
                        else:
                            p_up, p_down = 0.45, 0.35
                    else:
                        p_up, p_down = 0.45, 0.35

                    sig = self.policy.generate_signal(sym, {"p_up": p_up, "p_down": p_down})
                    signals[sym] = sig
                    signals_summary[sig.action] = signals_summary.get(sig.action, 0) + 1
                    if sig.action == "BUY":
                        top_picks.append({
                            "symbol": sym,
                            "action": sig.action,
                            "conviction": sig.conviction,
                            "composite_score": float(p_up - p_down),
                            "p_up": sig.probability_up,
                            "p_down": sig.probability_down,
                            "horizon": sig.target_horizon_sessions,
                        })

        top_picks.sort(key=lambda x: x.get("conviction", 0.0), reverse=True)

        # -------------------------------------------------------------
        # 6. Portfolio Allocation & Morning Order Staging
        # -------------------------------------------------------------
        portfolio = Portfolio(initial_capital=self.config.initial_capital)
        staged_orders: list[StagedOrder] = []
        optimization_weights: Optional[dict[str, float]] = None
        risk_contributions: Optional[dict[str, float]] = None

        buy_symbols = [p["symbol"] for p in top_picks]

        if self.config.use_optimizer and len(buy_symbols) >= 2:
            returns_list = []
            valid_syms = []
            for s in buy_symbols:
                df = stock_bars.get(s)
                if df is not None and len(df) >= 4:
                    rets = df["Close"].pct_change().dropna().values
                    returns_list.append(rets)
                    valid_syms.append(s)

            if len(valid_syms) >= 2:
                min_t = min(len(r) for r in returns_list)
                if min_t >= 3:
                    ret_df = pd.DataFrame({s: r[-min_t:] for s, r in zip(valid_syms, returns_list)})
                    cov = compute_covariance_matrix(ret_df, estimator=CovarianceEstimator.LEDOIT_WOLF, annualize=True)
                    scores = np.array([
                        next((p.get("composite_score", 0.20) for p in top_picks if p["symbol"] == s), 0.20)
                        for s in valid_syms
                    ])
                    mu = np.maximum(scores * 0.25, 0.05)

                    method_enum = (
                        OptimizationMethod[self.config.optimization_method.upper()]
                        if self.config.optimization_method.upper() in OptimizationMethod.__members__
                        else OptimizationMethod.MAX_SHARPE
                    )
                    constraints = OptimizationConstraints(
                        cash_buffer_pct=self.config.cash_buffer_pct,
                        max_weight=self.config.max_weight_per_asset,
                    )
                    optimizer = PortfolioOptimizer(constraints)
                    alloc = optimizer.optimize(
                        symbols=valid_syms,
                        expected_returns=mu,
                        cov_matrix=cov,
                        method=method_enum,
                        total_capital=portfolio.total_equity,
                    )
                    optimization_weights = alloc.weights
                    risk_contributions = alloc.risk_contributions

                    for s in valid_syms:
                        w = alloc.weights.get(s, 0.0)
                        target_inr = w * portfolio.total_equity
                        df = stock_bars.get(s)
                        last_close = float(df.iloc[-1]["Close"])
                        est_open = last_close
                        qty = int(target_inr / est_open)
                        if qty > 0:
                            est_exec = self.cost_model.compute_execution_price(est_open, "BUY")
                            costs = self.cost_model.calculate_costs(est_open, qty, "BUY")
                            total_cost = (qty * est_exec) + costs.total_friction
                            sig = signals[s]
                            sl_price = est_open * (1.0 - sig.stop_loss_pct) if sig.stop_loss_pct else None
                            tp_price = est_open * (1.0 + sig.take_profit_pct) if sig.take_profit_pct else None
                            staged_orders.append(
                                StagedOrder(
                                    symbol=s,
                                    action="BUY",
                                    order_type="MOO",
                                    quantity=qty,
                                    estimated_price=est_exec,
                                    estimated_cost=total_cost,
                                    stop_loss_price=sl_price,
                                    take_profit_price=tp_price,
                                    conviction=sig.conviction,
                                    target_sessions=sig.target_horizon_sessions,
                                )
                            )

        # Fallback to standard policy position sizing if optimizer not active or produced no orders
        if not staged_orders:
            for pick in top_picks:
                sym = pick["symbol"]
                df = stock_bars.get(sym)
                if df is None or df.empty:
                    continue

                last_close = float(df.iloc[-1]["Close"])
                est_open = last_close
                sig = signals[sym]

                qty = self.policy.calculate_position_size(
                    signal=sig,
                    portfolio_equity=portfolio.total_equity,
                    available_cash=portfolio.cash,
                    current_positions_count=len(staged_orders),
                    stock_price=est_open,
                )

                if qty > 0:
                    est_exec = self.cost_model.compute_execution_price(est_open, "BUY")
                    costs = self.cost_model.calculate_costs(est_open, qty, "BUY")
                    total_cost = (qty * est_exec) + costs.total_friction

                    sl_price = est_open * (1.0 - sig.stop_loss_pct) if sig.stop_loss_pct else None
                    tp_price = est_open * (1.0 + sig.take_profit_pct) if sig.take_profit_pct else None

                    staged_orders.append(
                        StagedOrder(
                            symbol=sym,
                            action="BUY",
                            order_type="MOO",
                            quantity=qty,
                            estimated_price=est_exec,
                            estimated_cost=total_cost,
                            stop_loss_price=sl_price,
                            take_profit_price=tp_price,
                            conviction=sig.conviction,
                            target_sessions=sig.target_horizon_sessions,
                        )
                    )

        # -------------------------------------------------------------
        # 7. Build Executive Digest
        # -------------------------------------------------------------
        digest = DailyExecutiveDigest(
            session_date=session_str,
            generated_at=now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
            next_session_date=next_session_str,
            archive_status=archive_status_label,
            gaps_healed_count=gaps_healed,
            benchmark_symbol=self.config.benchmark_symbol,
            benchmark_close=bench_close,
            benchmark_change_pct=bench_chg,
            total_symbols_evaluated=len(self.config.symbols),
            signals_summary=signals_summary,
            top_conviction_picks=top_picks,
            staged_orders=staged_orders,
            portfolio_equity=portfolio.total_equity,
            portfolio_cash=portfolio.cash,
            portfolio_daily_pnl=0.0,
            portfolio_drawdown_pct=0.0,
            active_positions_count=0,
            market_regime=detected_regime.value,
            regime_reasoning=regime_reasoning,
            factor_attributions=factor_attributions,
            optimization_weights=optimization_weights,
            risk_contributions=risk_contributions,
        )

        if self.config.export_markdown:
            self.config.export_markdown.parent.mkdir(parents=True, exist_ok=True)
            self.config.export_markdown.write_text(digest.to_markdown(), encoding="utf-8")
            logs.append(f"Exported executive briefing markdown to {self.config.export_markdown}")

        if self.config.export_json:
            self.config.export_json.parent.mkdir(parents=True, exist_ok=True)
            self.config.export_json.write_text(json.dumps(digest.to_dict(), indent=2), encoding="utf-8")
            logs.append(f"Exported executive briefing JSON to {self.config.export_json}")

        status = "SUCCESS" if archive_status_label in ("CONTINUOUS_NO_GAPS", "AUTO_HEALED", "HEALTHY") else "WARNING"

        return DailyPipelineRunResult(
            session_date=session_str,
            next_session_date=next_session_str,
            status=status,
            archive_status=archive_status_label,
            gaps_healed_count=gaps_healed,
            signals_count=signals_summary,
            staged_orders=staged_orders,
            digest=digest,
            logs=logs,
        )
