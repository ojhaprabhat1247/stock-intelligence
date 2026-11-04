"""Real-time live market data feed adapter integrating WebSocket streams with surveillance and sentinels."""
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import logging
from typing import Any, Callable, Dict, List, Optional

from app.data.providers.angel_one_websocket import AngelOneWebSocketProvider
from app.execution.kill_switch import EmergencyKillSwitch
from app.execution.paper_broker import PaperBroker
from app.monitoring.interceptor import EmergencyOrderInterceptor
from app.monitoring.market_state import MarketStateTracker
from app.monitoring.sentinel import PositionSentinel, SentinelEvaluationReport
from app.simulation.portfolio import Portfolio

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class LiveTick:
    symbol: str
    price: float
    volume: float = 0.0
    timestamp: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


class LiveMarketFeedAdapter:
    """Bridges Angel One WebSocket tick streaming with real-time state tracking and position surveillance."""

    def __init__(
        self,
        symbols: Optional[List[str]] = None,
        ws_provider: Optional[AngelOneWebSocketProvider] = None,
        market_tracker: Optional[MarketStateTracker] = None,
        sentinel: Optional[PositionSentinel] = None,
        interceptor: Optional[EmergencyOrderInterceptor] = None,
        kill_switch: Optional[EmergencyKillSwitch] = None,
        auto_intercept: bool = True,
    ):
        self.symbols = symbols or ["INFY", "RELIANCE", "TCS"]
        self.ws_provider = ws_provider
        self.market_tracker = market_tracker or MarketStateTracker("NSE")
        self.sentinel = sentinel or PositionSentinel(enable_trailing_stop=True)
        self.interceptor = interceptor
        self.kill_switch = kill_switch
        self.auto_intercept = auto_intercept

        self.last_prices: Dict[str, float] = {}
        self.total_ticks_processed = 0
        self.is_running = False

    def get_latest_price(self, symbol: str) -> Optional[float]:
        """Returns the most recent price observed for symbol."""
        return self.last_prices.get(symbol)

    def process_tick(
        self,
        tick: LiveTick,
        portfolio: Optional[Portfolio] = None,
    ) -> Dict[str, Any]:
        """Ingests a real-time price tick, updates state tracker, and evaluates active position sentinels."""
        now_iso = tick.timestamp or datetime.now(timezone.utc).isoformat()
        self.last_prices[tick.symbol] = tick.price
        self.total_ticks_processed += 1

        # 1. Update Market Tracker if supported
        if self.market_tracker and hasattr(self.market_tracker, "update_tick"):
            try:
                self.market_tracker.update_tick(
                    symbol=tick.symbol,
                    price=tick.price,
                    volume=tick.volume,
                    timestamp=now_iso,
                )
            except Exception:
                pass

        # 2. Check Emergency Kill-Switch State
        if self.kill_switch and self.kill_switch.is_halted():
            logger.warning(f"System in emergency halt; skipping order executions for {tick.symbol}")
            return {
                "tick": tick.to_dict(),
                "status": "HALTED",
                "triggers_count": 0,
            }

        # 3. Sentinel Evaluation
        triggers = []
        trailing_stops_updated = []
        emergency_orders_count = 0

        if portfolio:
            report: SentinelEvaluationReport = self.sentinel.evaluate(
                portfolio=portfolio,
                live_prices=self.last_prices,
            )
            triggers = report.triggers
            trailing_stops_updated = report.trailing_stops_updated

            # 4. Emergency Interceptor Execution on Trigger Breach
            if triggers and self.auto_intercept and self.interceptor:
                today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                orders = self.interceptor.intercept_and_execute(triggers, session_date=today_str)
                emergency_orders_count = len(orders)

        return {
            "symbol": tick.symbol,
            "price": tick.price,
            "total_ticks": self.total_ticks_processed,
            "triggers_count": len(triggers),
            "emergency_orders_executed": emergency_orders_count,
            "trailing_stops_updated": len(trailing_stops_updated),
        }

    def poll_ws_quotes(self, portfolio: Optional[Portfolio] = None) -> List[Dict[str, Any]]:
        """Polls latest quotes from the connected WebSocket provider."""
        if not self.ws_provider or not self.ws_provider.is_connected:
            return []

        results = []
        for sym in self.symbols:
            try:
                px = self.ws_provider.get_live_price(sym)
                if px and px > 0:
                    tick = LiveTick(symbol=sym, price=float(px))
                    res = self.process_tick(tick, portfolio=portfolio)
                    results.append(res)
            except Exception as e:
                logger.debug(f"Unable to read live quote for {sym}: {e}")
        return results

    def start(self) -> None:
        """Starts WebSocket subscription stream if provider is configured."""
        if self.ws_provider and not self.ws_provider.is_running:
            self.ws_provider.start()
        self.is_running = True

    def stop(self) -> None:
        """Stops WebSocket subscription stream."""
        if self.ws_provider and self.ws_provider.is_running:
            self.ws_provider.stop()
        self.is_running = False
