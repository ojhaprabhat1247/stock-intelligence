"""Angel One SmartAPI Live & Sandbox Broker Execution Gateway."""
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
from typing import Any, Dict, List, Optional
import pyotp

from app.config.settings import AngelOneSettings
from app.simulation.portfolio import Portfolio
from .models import ExecutionOrder, OrderSide, OrderStatus, OrderType
from .risk import PreTradeRiskConfig, RiskGatekeeper

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BrokerAccountStanding:
    client_id: str
    available_margin: float
    used_margin: float
    total_balance: float
    open_positions_count: int
    is_live: bool


class AngelOneExecutionGateway:
    """Production gateway connecting Stock Intelligence order decisions to Angel One SmartAPI."""

    def __init__(
        self,
        settings: Optional[AngelOneSettings] = None,
        client: Any = None,
        risk_config: Optional[PreTradeRiskConfig] = None,
        sandbox_mode: bool = True,
    ):
        if settings is None and not sandbox_mode:
            try:
                self.settings = AngelOneSettings.from_env()
            except Exception:
                self.settings = None
        else:
            self.settings = settings

        self.client = client
        self.risk_gatekeeper = RiskGatekeeper(risk_config)
        self.sandbox_mode = sandbox_mode
        self._authenticated = False
        self.order_history: List[ExecutionOrder] = []

    def authenticate(self) -> bool:
        """Authenticates with SmartAPI using TOTP if in live mode."""
        if self.sandbox_mode:
            self._authenticated = True
            return True

        if self.client is not None:
            self._authenticated = True
            return True

        if not self.settings:
            try:
                self.settings = AngelOneSettings.from_env()
            except Exception:
                self.settings = None

        if not self.settings:
            logger.warning("Angel One settings not configured in .env. Falling back to sandbox mode.")
            self.sandbox_mode = True
            self._authenticated = True
            return True

        try:
            from SmartApi import SmartConnect
            client = SmartConnect(api_key=self.settings.api_key)
            totp = pyotp.TOTP(self.settings.totp_secret).now()
            session_data = client.generateSession(
                self.settings.client_code,
                self.settings.mpin,
                totp,
            )
            if session_data and session_data.get("status"):
                self.client = client
                self._authenticated = True
                return True
            else:
                logger.error(f"Angel One session failed: {session_data}")
                return False
        except Exception as e:
            logger.error(f"Error authenticating with Angel One SmartAPI: {e}")
            return False

    def get_account_standing(self, portfolio: Optional[Portfolio] = None) -> BrokerAccountStanding:
        """Fetches live margin and account balances."""
        if self.sandbox_mode or not self.client:
            cash = portfolio.cash if portfolio else 1_000_000.0
            equity = portfolio.total_equity if portfolio else 1_000_000.0
            pos_count = len(portfolio.positions) if portfolio else 0
            return BrokerAccountStanding(
                client_id=self.settings.client_code if self.settings else "SANDBOX_CLIENT",
                available_margin=cash,
                used_margin=equity - cash,
                total_balance=equity,
                open_positions_count=pos_count,
                is_live=False,
            )

        try:
            rms = self.client.rmsLimit()
            data = rms.get("data", {}) if rms else {}
            net_avail = float(data.get("net", 0.0))
            utilized = float(data.get("utilizedAmount", 0.0))

            # Query positions if available
            pos_count = 0
            try:
                positions_resp = self.client.position()
                if positions_resp and positions_resp.get("status"):
                    pos_data = positions_resp.get("data") or []
                    pos_count = len(pos_data)
            except Exception:
                pos_count = 0

            return BrokerAccountStanding(
                client_id=self.settings.client_code,
                available_margin=net_avail,
                used_margin=utilized,
                total_balance=net_avail + utilized,
                open_positions_count=pos_count,
                is_live=True,
            )
        except Exception as e:
            logger.error(f"Failed to fetch RMS limits: {e}")
            return BrokerAccountStanding(
                client_id=self.settings.client_code if self.settings else "UNKNOWN",
                available_margin=0.0,
                used_margin=0.0,
                total_balance=0.0,
                open_positions_count=0,
                is_live=False,
            )

    def route_order(
        self,
        order: ExecutionOrder,
        portfolio: Portfolio,
        symbol_token: str = "99926000",
    ) -> ExecutionOrder:
        """Validates pre-trade risk constraints and executes order on Angel One."""
        # 1. Pre-trade Risk Validation
        valid, reason = self.risk_gatekeeper.validate_order(
            order=order,
            portfolio=portfolio,
            active_orders=self.order_history,
        )

        if not valid:
            order.status = OrderStatus.REJECTED
            order.rejection_reason = reason
            self.order_history.append(order)
            return order

        # 2. Execution (Live or Sandbox)
        now_iso = datetime.now(timezone.utc).isoformat()
        order.submitted_at = now_iso

        if self.sandbox_mode or self.client is None:
            # Simulated instant fill for sandbox
            order.status = OrderStatus.FILLED
            order.filled_at = now_iso
            order.fill_price = order.limit_price or 1000.0
            order.filled_quantity = order.quantity
            self.order_history.append(order)
            return order

        # Live SmartAPI Order Submission
        try:
            tradingsymbol = f"{order.symbol}-EQ" if not order.symbol.startswith("^") else order.symbol
            order_params = {
                "variety": "NORMAL",
                "tradingsymbol": tradingsymbol,
                "symboltoken": symbol_token,
                "transactiontype": order.side.value,
                "exchange": "NSE",
                "ordertype": "MARKET" if order.order_type in (OrderType.MARKET, OrderType.MARKET_ON_OPEN) else "LIMIT",
                "producttype": "DELIVERY",
                "duration": "DAY",
                "price": str(order.limit_price or 0.0),
                "quantity": str(order.quantity),
            }

            resp = self.client.placeOrder(order_params)
            if resp and resp.get("status"):
                order_id_broker = resp.get("data", {}).get("orderid", order.order_id)
                order.order_id = str(order_id_broker)
                order.status = OrderStatus.SUBMITTED
            else:
                order.status = OrderStatus.REJECTED
                order.rejection_reason = resp.get("message", "Broker rejected order")
        except Exception as e:
            order.status = OrderStatus.REJECTED
            order.rejection_reason = str(e)

        self.order_history.append(order)
        return order

    def cancel_order(self, order_id: str, variety: str = "NORMAL") -> bool:
        """Cancels an active order on Angel One SmartAPI or sandbox."""
        if self.sandbox_mode or self.client is None:
            for o in self.order_history:
                if o.order_id == order_id and o.status in (OrderStatus.PENDING, OrderStatus.SUBMITTED):
                    o.status = OrderStatus.CANCELLED
                    return True
            return False

        try:
            resp = self.client.cancelOrder(orderid=order_id, variety=variety)
            if resp and resp.get("status"):
                for o in self.order_history:
                    if o.order_id == order_id:
                        o.status = OrderStatus.CANCELLED
                return True
            return False
        except Exception as e:
            logger.error(f"Failed to cancel order {order_id} on Angel One: {e}")
            return False

    def cancel_all_orders(self) -> int:
        """Cancels all active submitted and pending orders."""
        cancelled = 0
        for o in list(self.order_history):
            if o.status in (OrderStatus.PENDING, OrderStatus.SUBMITTED):
                ok = self.cancel_order(o.order_id)
                if ok:
                    cancelled += 1
        return cancelled
