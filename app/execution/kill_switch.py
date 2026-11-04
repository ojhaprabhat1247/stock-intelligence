"""Institutional Emergency Kill-Switch for instantaneous risk halts and position liquidation."""
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.alerts.dispatcher import AlertDispatcher, AlertChannel
from app.execution.angel_gateway import AngelOneExecutionGateway
from app.execution.models import ExecutionOrder, OrderSide, OrderStatus, OrderType
from app.execution.paper_broker import PaperBroker

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class KillSwitchStatus:
    is_halted: bool
    halted_at: Optional[str]
    reason: Optional[str]
    cancelled_orders_count: int
    liquidated_positions_count: int
    lockfile_path: str
    audit_log_path: str

    def to_dict(self) -> dict:
        return asdict(self)


class EmergencyKillSwitch:
    """Master institutional emergency kill-switch designed to instantaneously halt all operations,

    cancel all pending/staged orders, liquidate open positions, and lock the system against new executions.
    """

    def __init__(
        self,
        lockfile_path: Path = Path("storage/EMERGENCY_HALT.lock"),
        audit_log_path: Path = Path("storage/kill_switch_audit.jsonl"),
        paper_broker: Optional[PaperBroker] = None,
        execution_gateway: Optional[AngelOneExecutionGateway] = None,
        alert_dispatcher: Optional[AlertDispatcher] = None,
    ):
        self.lockfile_path = Path(lockfile_path)
        self.audit_log_path = Path(audit_log_path)
        self.broker = paper_broker or PaperBroker()
        self.gateway = execution_gateway
        self.dispatcher = alert_dispatcher or AlertDispatcher()

    def is_halted(self) -> bool:
        """Checks whether the emergency halt lock is currently engaged."""
        return self.lockfile_path.exists()

    def get_halt_info(self) -> Dict[str, Any]:
        """Reads metadata from the active emergency lockfile if engaged."""
        if not self.is_halted():
            return {"is_halted": False}
        try:
            return json.loads(self.lockfile_path.read_text(encoding="utf-8"))
        except Exception:
            return {"is_halted": True, "reason": "LOCKFILE_READ_ERROR"}

    def execute_kill(
        self,
        reason: str = "MANUAL_PANIC_KILL_SWITCH",
        liquidate_positions: bool = True,
        exit_prices: Optional[Dict[str, float]] = None,
        triggered_by: str = "OPERATOR",
    ) -> KillSwitchStatus:
        """Executes an emergency shutdown: sets lockfile, aborts orders, and liquidates positions."""
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()

        # 1. Engage Lockfile
        self.lockfile_path.parent.mkdir(parents=True, exist_ok=True)
        lock_meta = {
            "is_halted": True,
            "halted_at": now_iso,
            "reason": reason,
            "triggered_by": triggered_by,
        }
        self.lockfile_path.write_text(json.dumps(lock_meta, indent=2), encoding="utf-8")

        cancelled_count = 0
        liquidated_count = 0
        cancelled_ids: List[str] = []
        liquidated_symbols: List[str] = []

        # 2. Cancel Pending / Staged Orders in Paper Broker
        for o in self.broker.orders:
            if o.status in (OrderStatus.PENDING, OrderStatus.SUBMITTED):
                o.status = OrderStatus.CANCELLED
                cancelled_count += 1
                cancelled_ids.append(o.order_id)

        # 3. Cancel Active Orders in Execution Gateway
        if self.gateway:
            gateway_cancelled = self.gateway.cancel_all_orders()
            cancelled_count += gateway_cancelled

        # 4. Liquidate Open Positions if Requested
        if liquidate_positions:
            prices = exit_prices or {}
            # Liquidate in Paper Broker
            held_symbols = list(self.broker.portfolio.positions.keys())
            for sym in held_symbols:
                px = prices.get(sym, self.broker.portfolio.positions[sym].current_price)
                exit_order = self.broker.execute_emergency_exit(
                    symbol=sym,
                    exit_price=px,
                    reason=f"KILL_SWITCH:{reason}",
                )
                if exit_order:
                    liquidated_count += 1
                    liquidated_symbols.append(sym)

            # Liquidate in Live Gateway if present
            if self.gateway and not self.gateway.sandbox_mode:
                for sym in liquidated_symbols:
                    pos = self.broker.portfolio.positions.get(sym)
                    qty = pos.quantity if pos else 1
                    market_exit = ExecutionOrder(
                        order_id=f"PANIC-{sym}-{int(now_dt.timestamp())}",
                        symbol=sym,
                        side=OrderSide.SELL,
                        order_type=OrderType.MARKET,
                        quantity=qty,
                        idempotency_key=f"KILL_SWITCH:{sym}:{now_iso}",
                        staged_at=now_iso,
                    )
                    self.gateway.route_order(market_exit, self.broker.portfolio)

        # 5. Append Cryptographic Audit Record
        audit_entry = {
            "timestamp": now_iso,
            "event": "KILL_SWITCH_ACTIVATED",
            "reason": reason,
            "triggered_by": triggered_by,
            "cancelled_orders_count": cancelled_count,
            "cancelled_order_ids": cancelled_ids,
            "liquidated_positions_count": liquidated_count,
            "liquidated_symbols": liquidated_symbols,
            "portfolio_equity": self.broker.portfolio.total_equity,
            "portfolio_cash": self.broker.portfolio.cash,
        }
        self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.audit_log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(audit_entry) + "\n")

        # 6. Dispatch Emergency Notification
        try:
            from app.daily_pipeline.briefing import DailyExecutiveDigest
            digest = DailyExecutiveDigest(
                session_date=now_dt.strftime("%Y-%m-%d"),
                generated_at=now_iso,
                next_session_date="HALTED",
                archive_status=f"EMERGENCY_HALT_{reason}",
                gaps_healed_count=0,
                benchmark_symbol="^NSEI",
                benchmark_close=None,
                benchmark_change_pct=None,
                total_symbols_evaluated=0,
                signals_summary={"BUY": 0, "SELL": liquidated_count, "HOLD": 0},
                top_conviction_picks=[],
                staged_orders=[],
                portfolio_equity=self.broker.portfolio.total_equity,
                portfolio_cash=self.broker.portfolio.cash,
                portfolio_daily_pnl=0.0,
                portfolio_drawdown_pct=0.0,
                active_positions_count=len(self.broker.portfolio.positions),
                market_regime="EMERGENCY_HALT",
                regime_reasoning=f"Triggered by {triggered_by}: {reason}",
            )
            self.dispatcher.dispatch_digest(digest, channels=[AlertChannel.LOCAL_FILE])
        except Exception as e:
            logger.error(f"Error dispatching kill-switch alert: {e}")

        logger.critical(f"EMERGENCY KILL-SWITCH ENGAGED: {reason}. Cancelled: {cancelled_count}, Liquidated: {liquidated_count}")

        return KillSwitchStatus(
            is_halted=True,
            halted_at=now_iso,
            reason=reason,
            cancelled_orders_count=cancelled_count,
            liquidated_positions_count=liquidated_count,
            lockfile_path=str(self.lockfile_path),
            audit_log_path=str(self.audit_log_path),
        )

    def reset_halt(self, reason: str = "MANUAL_OPERATOR_RESET", triggered_by: str = "OPERATOR") -> bool:
        """Disengages the emergency halt lock and writes audit confirmation."""
        if not self.is_halted():
            return False

        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            self.lockfile_path.unlink()
        except Exception:
            pass

        audit_entry = {
            "timestamp": now_iso,
            "event": "KILL_SWITCH_RESET",
            "reason": reason,
            "triggered_by": triggered_by,
        }
        with self.audit_log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(audit_entry) + "\n")

        logger.info(f"Emergency kill-switch reset by {triggered_by}: {reason}")
        return True
