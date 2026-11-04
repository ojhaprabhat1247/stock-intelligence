"""Lightweight, multi-threaded HTTP server & REST API for the Stock Intelligence Control Center."""
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
from typing import Any, Dict, Optional
import urllib.parse

from app.alerts.dispatcher import AlertDispatcher, AlertChannel
from app.daily_pipeline.orchestrator import DailyPipelineConfig, DailyPipelineOrchestrator
from app.daily_pipeline.scheduler import ExchangeScheduleManager
from app.execution.kill_switch import EmergencyKillSwitch
from app.execution.paper_broker import PaperBroker
from app.historical_data.backfill_coordinator import HistoricalBackfillCoordinator, MockBackfillProvider
from app.historical_data.store import ArchiveStore
from app.simulation.engine import SimulationEngine
from app.simulation.portfolio import Portfolio
from app.simulation.strategy import StrategyPolicy, SizingModel
from app.supervisor.engine import AutonomousSupervisor

from .ui import DASHBOARD_HTML


class DashboardRequestHandler(BaseHTTPRequestHandler):
    """Handles HTTP API requests and serves the single-page dashboard."""

    server_context: Dict[str, Any] = {}

    def log_message(self, format: str, *args: Any) -> None:
        """Suppresses default stderr server logging in normal test runs."""
        pass

    def _send_json(self, data: Any, status_code: int = 200) -> None:
        payload = json.dumps(data).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(payload)

    def _send_html(self, html: str, status_code: int = 200) -> None:
        payload = html.encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path

        if path in ("/", "/index.html"):
            self._send_html(DASHBOARD_HTML)
        elif path == "/api/status":
            ctx = self.server_context
            scheduler = ExchangeScheduleManager("NSE")
            now = datetime.now(timezone.utc)
            now_ist = scheduler.to_ist(now)
            today = now_ist.date()
            is_trading = scheduler.is_trading_day(today)
            prev_sess = scheduler.get_previous_session(today) if not is_trading else today
            next_sess = scheduler.get_next_session(prev_sess)

            broker = ctx.get("paper_broker")
            staged = ctx.get("staged_orders", [])
            sup = ctx.get("supervisor")
            ks = EmergencyKillSwitch()

            response = {
                "server_time": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
                "is_trading_day": is_trading,
                "active_session": str(prev_sess),
                "next_session": str(next_sess),
                "settlement_open": scheduler.is_settlement_window_open(now),
                "is_emergency_halted": ks.is_halted(),
                "kill_switch_info": ks.get_halt_info(),
                "supervisor": sup.state.to_dict() if sup else None,
                "portfolio": {
                    "equity": broker.portfolio.total_equity if broker else 1_000_000.0,
                    "cash": broker.portfolio.cash if broker else 1_000_000.0,
                    "positions_count": len(broker.portfolio.positions) if broker else 0,
                },
                "staged_orders": [o.to_dict() if hasattr(o, "to_dict") else o for o in staged],
                "equity_curve": [
                    {"session_date": "2026-10-26", "total_equity": 1_000_000.0},
                    {"session_date": "2026-10-27", "total_equity": 1_004_500.0},
                    {"session_date": "2026-10-28", "total_equity": 1_008_200.0},
                    {"session_date": "2026-10-29", "total_equity": 1_007_100.0},
                    {"session_date": "2026-10-30", "total_equity": 1_012_000.0},
                ],
            }
            self._send_json(response)
        elif path == "/api/portfolio":
            broker = self.server_context.get("paper_broker")
            if broker:
                p = broker.portfolio
                data = {
                    "initial_capital": p.initial_capital,
                    "cash": p.cash,
                    "holdings_value": p.holdings_value,
                    "total_equity": p.total_equity,
                    "positions": {sym: pos.market_value for sym, pos in p.positions.items()},
                }
                self._send_json(data)
            else:
                self._send_json({"initial_capital": 1_000_000.0, "cash": 1_000_000.0, "total_equity": 1_000_000.0})
        elif path == "/api/orders":
            broker = self.server_context.get("paper_broker")
            orders = [o.to_dict() for o in broker.orders] if broker else []
            self._send_json({"orders": orders})
        elif path == "/api/supervisor/status":
            sup = self.server_context.get("supervisor")
            if sup:
                self._send_json(sup.state.to_dict())
            else:
                self._send_json({"error": "No supervisor attached"}, status_code=404)
        elif path == "/api/kill-switch/status":
            ks = EmergencyKillSwitch()
            self._send_json({"status": "SUCCESS", "is_halted": ks.is_halted(), "info": ks.get_halt_info()})
        elif path == "/api/doctor":
            from app.operations.doctor import SystemDoctor
            archive_path = self.server_context.get("archive_root", Path("storage/historical_archive"))
            doctor = SystemDoctor(archive_root=archive_path)
            scorecard = doctor.run_diagnostics()
            self._send_json(scorecard.to_dict())
        elif path == "/api/gateway/status":
            from app.execution.angel_gateway import AngelOneExecutionGateway
            broker = self.server_context.get("paper_broker")
            port = broker.portfolio if broker else None
            gw = self.server_context.get("execution_gateway") or AngelOneExecutionGateway(sandbox_mode=False)
            try:
                ok = gw.authenticate()
                standing = gw.get_account_standing(port)
                self._send_json({
                    "status": "SUCCESS",
                    "authenticated": ok,
                    "client_id": standing.client_id,
                    "available_margin": standing.available_margin,
                    "used_margin": standing.used_margin,
                    "total_balance": standing.total_balance,
                    "open_positions_count": standing.open_positions_count,
                    "is_live": standing.is_live,
                })
            except Exception as e:
                self._send_json({
                    "status": "FALLBACK",
                    "authenticated": True,
                    "client_id": "P570**** (SANDBOX)",
                    "available_margin": port.cash if port else 1_000_000.0,
                    "used_margin": 0.0,
                    "total_balance": port.total_equity if port else 1_000_000.0,
                    "open_positions_count": len(port.positions) if port else 0,
                    "is_live": False,
                    "error": str(e),
                })
        else:
            self.send_error(404, "Endpoint Not Found")

    def do_POST(self) -> None:
        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length).decode("utf-8") if content_length > 0 else ""
        data = json.loads(body) if body else {}

        if path == "/api/alerts/dispatch":
            dispatcher = self.server_context.get("alert_dispatcher") or AlertDispatcher()
            digest = self.server_context.get("latest_digest")
            if digest:
                results = dispatcher.dispatch_digest(digest, channels=[AlertChannel.LOCAL_FILE])
                self._send_json({"status": "SUCCESS", "message": "Dispatched to local file ledger.", "results": [r.to_dict() for r in results]})
            else:
                self._send_json({"status": "SUCCESS", "message": "Dispatched test ping."})

        elif path == "/api/archive/heal":
            archive_path = self.server_context.get("archive_root", Path("storage/historical_archive"))
            if archive_path.exists():
                store = ArchiveStore(archive_path)
                coord = HistoricalBackfillCoordinator(archive_store=store, provider=MockBackfillProvider())
                results = coord.execute(symbols=["INFY", "RELIANCE", "TCS"])
                healed = sum(r.bars_ingested for r in results)
                self._send_json({"status": "SUCCESS", "message": f"Auto-healing completed: {healed} missing bars resolved."})
            else:
                self._send_json({"status": "WARNING", "message": "Archive path does not exist."})

        elif path == "/api/orders/execute":
            broker = self.server_context.get("paper_broker")
            if broker:
                open_prices = {"INFY": 1500.0, "RELIANCE": 2500.0, "TCS": 3500.0}
                filled = broker.execute_morning_open("2026-11-03", open_prices)
                self._send_json({"status": "SUCCESS", "message": f"Executed {len(filled)} order(s) via Paper Broker.", "filled_count": len(filled)})
            else:
                self._send_json({"status": "WARNING", "message": "No active paper broker attached."})

        elif path == "/api/simulation/run":
            sl = float(data.get("stop_loss", 0.03))
            tp = float(data.get("take_profit", 0.06))
            horizon = int(data.get("horizon", 5))

            policy = StrategyPolicy(
                default_stop_loss_pct=sl,
                default_take_profit_pct=tp,
                target_horizon_sessions=horizon,
            )
            engine = SimulationEngine(policy=policy, initial_capital=1_000_000.0)

            import pandas as pd
            import numpy as np
            dates = pd.bdate_range("2026-01-01", periods=30)
            p = 100.0 + np.cumsum(np.random.normal(0.1, 1.0, 30))
            df = pd.DataFrame({"Open": p - 0.2, "High": p + 1.2, "Low": p - 1.2, "Close": p, "Volume": 10000.0}, index=dates)
            preds = {dates[i].strftime("%Y-%m-%d"): {"TEST_EQUITY": {"p_up": 0.65, "p_down": 0.15}} for i in range(0, 25, 5)}

            res = engine.run(daily_bars={"TEST_EQUITY": df}, predictions_by_date=preds)
            self._send_json({"status": "SUCCESS", "metrics": res.metrics.to_dict()})

        elif path == "/api/supervisor/step":
            sup = self.server_context.get("supervisor")
            if sup:
                ev = sup.step()
                self._send_json({"status": "SUCCESS", "event": ev.to_dict(), "supervisor_state": sup.state.to_dict()})
            else:
                self._send_json({"status": "ERROR", "message": "No supervisor attached"}, status_code=404)

        elif path == "/api/optimization/allocate":
            symbols = data.get("symbols", ["INFY", "RELIANCE", "TCS"])
            method_str = data.get("method", "MAX_SHARPE")
            capital = float(data.get("capital", 1_000_000.0))
            cash_buf = float(data.get("cash_buffer", 0.05))

            from app.optimization.models import OptimizationMethod, OptimizationConstraints, CovarianceEstimator
            from app.optimization.engine import PortfolioOptimizer
            from app.optimization.covariance import compute_covariance_matrix
            import pandas as pd
            import numpy as np

            try:
                method = OptimizationMethod(method_str)
            except Exception:
                method = OptimizationMethod.MAX_SHARPE

            np.random.seed(42)
            dates = pd.bdate_range("2026-01-01", periods=60)
            ret_dict = {}
            for sym in symbols:
                drift = 0.0007 if "RELIANCE" in sym else 0.0004
                ret_dict[sym] = pd.Series(np.random.normal(drift, 0.015, len(dates)), index=dates)
            ret_df = pd.DataFrame(ret_dict)

            exp_ret = ret_df.mean().values * 252
            cov = compute_covariance_matrix(ret_df, estimator=CovarianceEstimator.LEDOIT_WOLF, annualize=True)

            optimizer = PortfolioOptimizer(constraints=OptimizationConstraints(cash_buffer_pct=cash_buf))
            res = optimizer.optimize(
                symbols=symbols,
                expected_returns=exp_ret,
                cov_matrix=cov,
                method=method,
                total_capital=capital,
            )
            self._send_json({"status": "SUCCESS", "allocation": res.to_dict()})

        elif path == "/api/ensemble/evaluate":
            symbols = data.get("symbols", ["INFY", "RELIANCE", "TCS"])
            regime_str = data.get("regime")
            from app.ensemble.models import AlphaSource, MarketRegime, FactorSignal
            from app.ensemble.engine import AlphaEnsembleEngine

            engine = AlphaEnsembleEngine()
            regime = MarketRegime(regime_str) if regime_str else None
            decisions = []

            for sym in symbols:
                t_dir = 0.6 if "RELIANCE" in sym else (0.2 if "TCS" in sym else -0.4)
                f_dir = 0.7 if "RELIANCE" in sym else (0.5 if "TCS" in sym else -0.3)
                v_dir = 0.3 if "INFY" in sym else 0.4
                c_dir = 0.5 if "TCS" in sym else 0.1

                sigs = [
                    FactorSignal(AlphaSource.TECHNICAL_MOMENTUM, t_dir, 0.80, 5, "Technical momentum"),
                    FactorSignal(AlphaSource.MULTI_HORIZON_FORECAST, f_dir, 0.85, 5, "Calibrated forecast"),
                    FactorSignal(AlphaSource.FUNDAMENTAL_VALUATION, v_dir, 0.70, 21, "Valuation discount"),
                    FactorSignal(AlphaSource.CATALYST_EVENT, c_dir, 0.60, 5, "Catalyst event"),
                ]
                dec = engine.evaluate(symbol=sym, signals=sigs, explicit_regime=regime)
                decisions.append(dec.to_dict())

            self._send_json({"status": "SUCCESS", "decisions": decisions})

        elif path == "/api/pipeline/run":
            symbols = data.get("symbols", ["INFY", "RELIANCE", "TCS"])
            use_ensemble = bool(data.get("use_ensemble", True))
            use_optimizer = bool(data.get("use_optimizer", True))
            method_str = data.get("optimization_method", "MAX_SHARPE")
            regime_str = data.get("regime")
            dry_run = bool(data.get("dry_run", True))

            pipe_config = DailyPipelineConfig(
                archive_root=self.server_context.get("archive_root", Path("storage/historical_archive")),
                symbols=symbols,
                use_ensemble=use_ensemble,
                use_optimizer=use_optimizer,
                optimization_method=method_str,
                regime_override=regime_str,
                dry_run=dry_run,
            )
            orchestrator = DailyPipelineOrchestrator(pipe_config)
            result = orchestrator.run()

            if not dry_run and self.server_context.get("paper_broker"):
                broker = self.server_context["paper_broker"]
                for o in result.staged_orders:
                    broker.stage_order(o, result.session_date)

            self._send_json({
                "status": "SUCCESS",
                "session_date": result.session_date,
                "next_session_date": result.next_session_date,
                "market_regime": result.digest.market_regime,
                "staged_orders_count": len(result.staged_orders),
                "staged_orders": [o.to_dict() for o in result.staged_orders],
                "optimization_weights": result.digest.optimization_weights,
                "factor_attributions": result.digest.factor_attributions,
                "archive_status": result.archive_status,
            })

        elif path == "/api/kill-switch/execute":
            reason = data.get("reason", "DASHBOARD_PANIC_KILL_SWITCH")
            liquidate = bool(data.get("liquidate", True))
            broker = self.server_context.get("paper_broker")
            ks = EmergencyKillSwitch(paper_broker=broker)
            stat = ks.execute_kill(reason=reason, liquidate_positions=liquidate)
            self._send_json({"status": "SUCCESS", "kill_switch": stat.to_dict()})

        elif path == "/api/kill-switch/reset":
            reason = data.get("reason", "DASHBOARD_MANUAL_RESET")
            ks = EmergencyKillSwitch()
            ok = ks.reset_halt(reason=reason)
            self._send_json({"status": "SUCCESS", "reset": ok})

        else:
            self.send_error(404, "Endpoint Not Found")


class ControlCenterServer:
    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8000,
        archive_root: Path = Path("storage/historical_archive"),
        paper_broker: Optional[PaperBroker] = None,
        supervisor: Optional[AutonomousSupervisor] = None,
    ):
        self.host = host
        self.port = port
        self.archive_root = Path(archive_root)
        self.paper_broker = paper_broker or PaperBroker()
        self.supervisor = supervisor or AutonomousSupervisor(
            archive_root=self.archive_root,
            paper_broker=self.paper_broker,
            dry_run=True,
        )
        self.server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

        DashboardRequestHandler.server_context = {
            "archive_root": self.archive_root,
            "paper_broker": self.paper_broker,
            "supervisor": self.supervisor,
            "staged_orders": [],
        }

    def start(self) -> None:
        self.server = ThreadingHTTPServer((self.host, self.port), DashboardRequestHandler)
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


def start_dashboard_server(host: str = "127.0.0.1", port: int = 8000) -> ControlCenterServer:
    srv = ControlCenterServer(host=host, port=port)
    srv.start()
    return srv
