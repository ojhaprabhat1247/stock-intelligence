"""Emergency order interceptor for auto-executing stop-loss and take-profit triggers."""
from datetime import datetime, timezone
from typing import List, Optional

from app.alerts.dispatcher import AlertDispatcher, AlertChannel
from app.execution.models import ExecutionOrder
from app.execution.paper_broker import PaperBroker
from .sentinel import TriggerEvent


class EmergencyOrderInterceptor:
    """Safeguards capital by immediately converting trigger events into executed market exit orders."""

    def __init__(
        self,
        paper_broker: PaperBroker,
        alert_dispatcher: Optional[AlertDispatcher] = None,
    ):
        self.broker = paper_broker
        self.dispatcher = alert_dispatcher or AlertDispatcher()

    def intercept_and_execute(
        self,
        triggers: List[TriggerEvent],
        session_date: str,
    ) -> List[ExecutionOrder]:
        executed_orders: List[ExecutionOrder] = []
        now_iso = datetime.now(timezone.utc).isoformat()

        for ev in triggers:
            symbol = ev.symbol
            if symbol not in self.broker.portfolio.positions:
                continue

            # Execute immediate emergency exit on broker
            order = self.broker.execute_emergency_exit(
                symbol=symbol,
                exit_price=ev.current_price,
                reason=f"SENTINEL_{ev.trigger_type.value}",
            )

            if order:
                executed_orders.append(order)

            # Dispatch critical alert
            try:
                from app.daily_pipeline.briefing import DailyExecutiveDigest
                digest = DailyExecutiveDigest(
                    session_date=session_date,
                    generated_at=now_iso,
                    next_session_date=session_date,
                    archive_status="EMERGENCY_TRIGGER_FIRED",
                    gaps_healed_count=0,
                    benchmark_symbol="^NSEI",
                    benchmark_close=None,
                    benchmark_change_pct=None,
                    total_symbols_evaluated=1,
                    signals_summary={"BUY": 0, "SELL": 1, "HOLD": 0},
                    top_conviction_picks=[],
                    staged_orders=[],
                    portfolio_equity=self.broker.portfolio.total_equity,
                    portfolio_cash=self.broker.portfolio.cash,
                    portfolio_daily_pnl=0.0,
                    portfolio_drawdown_pct=0.0,
                    active_positions_count=len(self.broker.portfolio.positions),
                )
                self.dispatcher.dispatch_digest(digest, channels=[AlertChannel.LOCAL_FILE])
            except Exception:
                pass

        return executed_orders
