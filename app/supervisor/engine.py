"""Autonomous hedge fund supervisor coordinating lifecycle, surveillance, execution, and research."""
from datetime import datetime, date, time, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
import zoneinfo

from app.alerts.dispatcher import AlertDispatcher, AlertChannel
from app.daily_pipeline.orchestrator import DailyPipelineConfig, DailyPipelineOrchestrator
from app.daily_pipeline.scheduler import ExchangeScheduleManager, IST
from app.execution.angel_gateway import AngelOneExecutionGateway
from app.execution.models import ExecutionOrder, OrderSide, OrderStatus, OrderType
from app.execution.paper_broker import PaperBroker
from app.monitoring.interceptor import EmergencyOrderInterceptor
from app.monitoring.market_state import MarketStateTracker
from app.monitoring.sentinel import PositionSentinel
from .state import SupervisorPhase, SupervisorState, SupervisorEvent


class AutonomousSupervisor:
    """Master orchestrator supervising market open execution, intraday surveillance,

    and post-market settlement with zero manual intervention required.
    """

    def __init__(
        self,
        archive_root: Path = Path("storage/historical_archive"),
        symbols: Optional[List[str]] = None,
        paper_broker: Optional[PaperBroker] = None,
        execution_gateway: Optional[AngelOneExecutionGateway] = None,
        alert_dispatcher: Optional[AlertDispatcher] = None,
        dry_run: bool = False,
        use_ensemble: bool = True,
        use_optimizer: bool = True,
        optimization_method: str = "MAX_SHARPE",
    ):
        self.archive_root = Path(archive_root)
        self.symbols = symbols or ["INFY", "RELIANCE", "TCS"]
        self.scheduler = ExchangeScheduleManager("NSE")
        self.market_tracker = MarketStateTracker("NSE")
        self.broker = paper_broker or PaperBroker()
        self.gateway = execution_gateway
        self.dispatcher = alert_dispatcher or AlertDispatcher()
        self.sentinel = PositionSentinel(enable_trailing_stop=True)
        self.interceptor = EmergencyOrderInterceptor(self.broker, self.dispatcher)
        self.dry_run = dry_run
        self.use_ensemble = use_ensemble
        self.use_optimizer = use_optimizer
        self.optimization_method = optimization_method

        now_ist = self.scheduler.to_ist(datetime.now(timezone.utc))
        today = now_ist.date()
        is_trading = self.scheduler.is_trading_day(today)
        prev_sess = self.scheduler.get_previous_session(today) if not is_trading else today
        next_sess = self.scheduler.get_next_session(prev_sess)

        self.state = SupervisorState(
            current_phase=SupervisorPhase.OFF_MARKET_IDLE,
            active_session=str(prev_sess),
            next_session=str(next_sess),
            is_trading_day=is_trading,
            portfolio_equity=self.broker.portfolio.total_equity,
        )
        self._last_processed_date = today

    def determine_phase(self, now_ist: datetime) -> SupervisorPhase:
        today = now_ist.date()
        if not self.scheduler.is_trading_day(today):
            return SupervisorPhase.OFF_MARKET_IDLE

        cur_t = now_ist.time()
        if cur_t < time(9, 0):
            return SupervisorPhase.OFF_MARKET_IDLE
        elif time(9, 0) <= cur_t < time(9, 15):
            return SupervisorPhase.PRE_MARKET_STAGING
        elif time(9, 15) <= cur_t < time(9, 16):
            return SupervisorPhase.MARKET_OPEN_EXECUTION
        elif time(9, 16) <= cur_t < time(15, 30):
            return SupervisorPhase.INTRADAY_SURVEILLANCE
        elif time(15, 30) <= cur_t < time(15, 45):
            return SupervisorPhase.OFF_MARKET_IDLE  # Cooldown before settlement
        else:
            return SupervisorPhase.POST_MARKET_SETTLEMENT

    def step(
        self,
        now: Optional[datetime] = None,
        live_prices: Optional[Dict[str, float]] = None,
    ) -> SupervisorEvent:
        now_dt = now or datetime.now(timezone.utc)
        now_ist = self.scheduler.to_ist(now_dt)
        today = now_ist.date()

        # Handle Date Rollover
        if today != self._last_processed_date:
            self._last_processed_date = today
            self.state.morning_orders_executed_today = False
            self.state.daily_settlement_run_today = False
            self.state.is_trading_day = self.scheduler.is_trading_day(today)

        phase = self.determine_phase(now_ist)
        self.state.current_phase = phase
        self.state.last_heartbeat = now_ist.strftime("%Y-%m-%d %H:%M:%S IST")
        self.state.portfolio_equity = self.broker.portfolio.total_equity
        self.state.active_positions_count = len(self.broker.portfolio.positions)

        session_str = str(today if self.state.is_trading_day else self.scheduler.get_previous_session(today))

        # -----------------------------------------------------------------
        # Phase 1: Pre-Market Staging (09:00 - 09:15 IST)
        # -----------------------------------------------------------------
        if phase == SupervisorPhase.PRE_MARKET_STAGING:
            return SupervisorEvent(
                timestamp=self.state.last_heartbeat,
                phase=phase,
                action_taken="STAGING_VERIFIED",
                details={"active_session": session_str, "staged_orders_count": len(self.broker.orders)},
            )

        # -----------------------------------------------------------------
        # Phase 2: Market Open Execution (09:15 - 09:16 IST)
        # -----------------------------------------------------------------
        elif phase == SupervisorPhase.MARKET_OPEN_EXECUTION:
            if not self.state.morning_orders_executed_today:
                prices = live_prices or {s: 1500.0 for s in self.symbols}
                gateway_orders = []
                if self.gateway:
                    for o in self.broker.orders:
                        if o.status in (OrderStatus.PENDING, OrderStatus.SUBMITTED):
                            exec_o = ExecutionOrder(
                                order_id=f"ANGEL-{o.order_id}",
                                symbol=o.symbol,
                                side=o.side,
                                order_type=o.order_type,
                                quantity=o.quantity,
                                idempotency_key=f"ANGEL:{o.idempotency_key}",
                                staged_at=now_ist.isoformat(),
                                limit_price=o.limit_price,
                            )
                            gateway_orders.append(self.gateway.route_order(exec_o, self.broker.portfolio))

                filled = self.broker.execute_morning_open(session_str, prices)
                self.state.morning_orders_executed_today = True
                return SupervisorEvent(
                    timestamp=self.state.last_heartbeat,
                    phase=phase,
                    action_taken="MORNING_ORDERS_EXECUTED",
                    details={
                        "filled_count": len(filled),
                        "prices": prices,
                        "gateway_orders_routed": len(gateway_orders),
                    },
                )
            else:
                return SupervisorEvent(
                    timestamp=self.state.last_heartbeat,
                    phase=phase,
                    action_taken="ALREADY_EXECUTED_TODAY",
                    details={"session": session_str},
                )

        # -----------------------------------------------------------------
        # Phase 3: Intraday Surveillance (09:16 - 15:30 IST)
        # -----------------------------------------------------------------
        elif phase == SupervisorPhase.INTRADAY_SURVEILLANCE:
            self.state.surveillance_ticks += 1
            prices = live_prices or {s: 1500.0 for s in self.symbols}

            # Dynamic regime-conditioned trailing stop parameterization
            if self.state.market_regime == "HIGH_VOLATILITY":
                self.sentinel.trailing_stop_pct = 0.05
            elif self.state.market_regime == "BEAR_TRENDING":
                self.sentinel.trailing_stop_pct = 0.025
            else:
                self.sentinel.trailing_stop_pct = 0.03

            report = self.sentinel.evaluate(self.broker.portfolio, prices, now=now_dt)

            emergency_orders = []
            if report.triggers:
                if self.gateway:
                    for trig in report.triggers:
                        exit_o = ExecutionOrder(
                            order_id=f"ANGEL-EMERGENCY-{trig.symbol}-{int(now_dt.timestamp())}",
                            symbol=trig.symbol,
                            side=OrderSide.SELL,
                            order_type=OrderType.MARKET,
                            quantity=trig.quantity,
                            idempotency_key=f"ANGEL:EMERGENCY:{trig.symbol}:{session_str}",
                            staged_at=now_ist.isoformat(),
                        )
                        self.gateway.route_order(exit_o, self.broker.portfolio)

                emergency_orders = self.interceptor.intercept_and_execute(report.triggers, session_str)
                self.state.emergency_exits_count += len(emergency_orders)

            return SupervisorEvent(
                timestamp=self.state.last_heartbeat,
                phase=phase,
                action_taken="SURVEILLANCE_EVALUATED",
                details={
                    "tick": self.state.surveillance_ticks,
                    "triggers_count": len(report.triggers),
                    "emergency_orders_filled": len(emergency_orders),
                    "trailing_stops_ratcheted": len(report.trailing_stops_updated),
                    "trailing_stop_pct": self.sentinel.trailing_stop_pct,
                },
            )

        # -----------------------------------------------------------------
        # Phase 4: Post-Market Settlement & Self-Healing (15:45+ IST)
        # -----------------------------------------------------------------
        elif phase == SupervisorPhase.POST_MARKET_SETTLEMENT:
            if not self.state.daily_settlement_run_today:
                pipe_config = DailyPipelineConfig(
                    archive_root=self.archive_root,
                    symbols=self.symbols,
                    as_of=now_dt,
                    auto_backfill=True,
                    dry_run=self.dry_run,
                    use_ensemble=self.use_ensemble,
                    use_optimizer=self.use_optimizer,
                    optimization_method=self.optimization_method,
                )
                orchestrator = DailyPipelineOrchestrator(pipe_config)
                result = orchestrator.run()

                if result.digest.market_regime:
                    self.state.market_regime = result.digest.market_regime

                # Stage new morning orders in broker
                for o in result.staged_orders:
                    self.broker.stage_order(o, session_str)

                # Dispatch briefing alert
                self.dispatcher.dispatch_digest(result.digest, channels=[AlertChannel.LOCAL_FILE])

                self.state.daily_settlement_run_today = True
                return SupervisorEvent(
                    timestamp=self.state.last_heartbeat,
                    phase=phase,
                    action_taken="DAILY_SETTLEMENT_COMPLETE",
                    details={
                        "archive_status": result.archive_status,
                        "gaps_healed": result.gaps_healed_count,
                        "staged_for_tomorrow": len(result.staged_orders),
                        "market_regime": self.state.market_regime,
                    },
                )
            else:
                return SupervisorEvent(
                    timestamp=self.state.last_heartbeat,
                    phase=phase,
                    action_taken="SETTLEMENT_ALREADY_RUN_TODAY",
                    details={"session": session_str},
                )

        # -----------------------------------------------------------------
        # Phase 5: Off-Market Idle
        # -----------------------------------------------------------------
        else:
            return SupervisorEvent(
                timestamp=self.state.last_heartbeat,
                phase=phase,
                action_taken="IDLE_WAITING_FOR_NEXT_SESSION",
                details={"next_session": self.state.next_session},
            )
