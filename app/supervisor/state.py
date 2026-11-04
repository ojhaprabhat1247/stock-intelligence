"""Autonomous supervisor lifecycle states, events, and accounting dataclasses."""
from dataclasses import dataclass, asdict
from enum import Enum
from typing import Any, Dict, Optional


class SupervisorPhase(str, Enum):
    OFF_MARKET_IDLE = "OFF_MARKET_IDLE"
    PRE_MARKET_STAGING = "PRE_MARKET_STAGING"
    MARKET_OPEN_EXECUTION = "MARKET_OPEN_EXECUTION"
    INTRADAY_SURVEILLANCE = "INTRADAY_SURVEILLANCE"
    POST_MARKET_SETTLEMENT = "POST_MARKET_SETTLEMENT"


@dataclass(frozen=True)
class SupervisorEvent:
    timestamp: str
    phase: SupervisorPhase
    action_taken: str
    details: Dict[str, Any]

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SupervisorState:
    current_phase: SupervisorPhase
    active_session: str
    next_session: str
    is_trading_day: bool
    morning_orders_executed_today: bool = False
    daily_settlement_run_today: bool = False
    last_heartbeat: Optional[str] = None
    surveillance_ticks: int = 0
    emergency_exits_count: int = 0
    active_positions_count: int = 0
    portfolio_equity: float = 1_000_000.0
    market_regime: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)
