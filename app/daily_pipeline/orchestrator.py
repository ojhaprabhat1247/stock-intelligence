"""Automated Daily Operational Pipeline Orchestrator for Indian Equities."""
from dataclasses import dataclass, field
from datetime import datetime, date, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
import json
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
        # 4. Generate Predictions & Strategy Signals
        # -------------------------------------------------------------
        predictions = (
            self.config.predictions_override.get(session_str, {})
            if self.config.predictions_override
            else {}
        )

        # If no override, generate heuristic technical baseline predictions from bar momentum
        if not predictions and stock_bars:
            for sym, df in stock_bars.items():
                if sym == self.config.benchmark_symbol or df.empty:
                    continue
                if session_str in df.index:
                    loc = df.index.get_loc(session_str)
                    if loc >= 4:
                        # 5-day return momentum heuristic
                        r5 = (df.iloc[loc]["Close"] / df.iloc[loc - 4]["Close"]) - 1.0
                        if r5 > 0.02:
                            p_up, p_down = 0.60, 0.15
                        elif r5 < -0.02:
                            p_up, p_down = 0.15, 0.55
                        else:
                            p_up, p_down = 0.40, 0.35
                    else:
                        p_up, p_down = 0.45, 0.35
                    predictions[sym] = {"p_up": p_up, "p_down": p_down}

        signals: Dict[str, StrategySignal] = {}
        signals_summary = {"BUY": 0, "SELL": 0, "HOLD": 0}
        top_picks: list[dict[str, Any]] = []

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
                    "p_up": sig.probability_up,
                    "p_down": sig.probability_down,
                    "horizon": sig.target_horizon_sessions,
                })

        top_picks.sort(key=lambda x: x["conviction"], reverse=True)

        # -------------------------------------------------------------
        # 5. Portfolio Standing & Morning Order Staging
        # -------------------------------------------------------------
        portfolio = Portfolio(initial_capital=self.config.initial_capital)
        staged_orders: list[StagedOrder] = []

        for pick in top_picks:
            sym = pick["symbol"]
            df = stock_bars.get(sym)
            if df is None or df.empty:
                continue

            last_close = float(df.iloc[-1]["Close"])
            # Estimate tomorrow morning open price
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
        # 6. Build Executive Digest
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
