"""Real-time market session state tracking for the National Stock Exchange of India (NSE)."""
from datetime import datetime, date, time, timedelta, timezone
from enum import Enum
from typing import Optional
import zoneinfo

from app.daily_pipeline.scheduler import ExchangeScheduleManager, IST

PRE_OPEN_START = time(9, 0)
REGULAR_OPEN_START = time(9, 15)
REGULAR_MARKET_CLOSE = time(15, 30)
SETTLEMENT_TIME = time(15, 45)


class MarketSessionState(str, Enum):
    CLOSED = "CLOSED"
    PRE_OPEN = "PRE_OPEN"
    REGULAR_MARKET_OPEN = "REGULAR_MARKET_OPEN"
    POST_MARKET = "POST_MARKET"
    POST_MARKET_SETTLEMENT = "POST_MARKET_SETTLEMENT"


class MarketStateTracker:
    """Accurately determines intraday session phases and trading status."""

    def __init__(self, exchange: str = "NSE"):
        self.scheduler = ExchangeScheduleManager(exchange)

    def to_ist(self, dt: datetime) -> datetime:
        return self.scheduler.to_ist(dt)

    def get_state(self, now: Optional[datetime] = None) -> MarketSessionState:
        now_dt = now or datetime.now(timezone.utc)
        now_ist = self.to_ist(now_dt)
        today = now_ist.date()

        if not self.scheduler.is_trading_day(today):
            return MarketSessionState.CLOSED

        cur_time = now_ist.time()

        if cur_time < PRE_OPEN_START:
            return MarketSessionState.CLOSED
        elif PRE_OPEN_START <= cur_time < REGULAR_OPEN_START:
            return MarketSessionState.PRE_OPEN
        elif REGULAR_OPEN_START <= cur_time < REGULAR_MARKET_CLOSE:
            return MarketSessionState.REGULAR_MARKET_OPEN
        elif REGULAR_MARKET_CLOSE <= cur_time < SETTLEMENT_TIME:
            return MarketSessionState.POST_MARKET
        else:
            return MarketSessionState.POST_MARKET_SETTLEMENT

    def is_live_trading_active(self, now: Optional[datetime] = None) -> bool:
        return self.get_state(now) == MarketSessionState.REGULAR_MARKET_OPEN

    def time_until_market_close(self, now: Optional[datetime] = None) -> timedelta:
        now_dt = now or datetime.now(timezone.utc)
        now_ist = self.to_ist(now_dt)
        close_dt = datetime.combine(now_ist.date(), REGULAR_MARKET_CLOSE, tzinfo=IST)
        return max(timedelta(0), close_dt - now_ist)

    def time_until_market_open(self, now: Optional[datetime] = None) -> timedelta:
        now_dt = now or datetime.now(timezone.utc)
        now_ist = self.to_ist(now_dt)
        today = now_ist.date()

        if self.scheduler.is_trading_day(today):
            open_dt = datetime.combine(today, REGULAR_OPEN_START, tzinfo=IST)
            if now_ist < open_dt:
                return open_dt - now_ist

        next_day = self.scheduler.get_next_session(today)
        next_open_dt = datetime.combine(next_day, REGULAR_OPEN_START, tzinfo=IST)
        return next_open_dt - now_ist
