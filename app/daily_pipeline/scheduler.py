"""Exchange calendar scheduling and session timing for Indian Equities (NSE).

Uses app.data.calendar_service with automatic fallback for robust session resolution.
"""
from datetime import datetime, date, time, timedelta, timezone
from typing import Sequence, Optional
import zoneinfo

from app.data.calendar_service import is_trading_day as _service_is_trading_day

IST = zoneinfo.ZoneInfo("Asia/Kolkata")
MARKET_OPEN_TIME = time(9, 15)
MARKET_CLOSE_TIME = time(15, 30)
SETTLEMENT_CAPTURE_TIME = time(15, 45)


class ExchangeScheduleManager:
    """Manages trading sessions, settlement timing, and scheduling for NSE."""

    def __init__(self, exchange: str = "NSE"):
        self.exchange = "NSE" if exchange.upper() in ("NSE", "XNSE") else exchange.upper()

    def to_ist(self, dt: datetime) -> datetime:
        if dt.tzinfo is None:
            return dt.replace(tzinfo=IST)
        return dt.astimezone(IST)

    def is_trading_day(self, target_date: date | datetime | str) -> bool:
        if isinstance(target_date, str):
            d = date.fromisoformat(target_date[:10])
        elif isinstance(target_date, datetime):
            d = self.to_ist(target_date).date()
        else:
            d = target_date

        try:
            return _service_is_trading_day(d, self.exchange)
        except Exception:
            # Fallback for years without verified calendar cache: standard Mon-Fri
            return d.weekday() < 5

    def sessions_between(self, start_date: date | str, end_date: date | str) -> list[date]:
        s = date.fromisoformat(str(start_date)[:10]) if isinstance(start_date, str) else start_date
        e = date.fromisoformat(str(end_date)[:10]) if isinstance(end_date, str) else end_date

        if s > e:
            return []

        cur = s
        sessions = []
        while cur <= e:
            if self.is_trading_day(cur):
                sessions.append(cur)
            cur += timedelta(days=1)
        return sessions

    def get_session(self, dt: datetime | date) -> Optional[date]:
        d = dt if isinstance(dt, date) and not isinstance(dt, datetime) else self.to_ist(dt).date()
        if self.is_trading_day(d):
            return d
        return None

    def get_previous_session(self, target_date: date | datetime) -> date:
        d = target_date if isinstance(target_date, date) and not isinstance(target_date, datetime) else self.to_ist(target_date).date()
        cur = d - timedelta(days=1)
        # Search backwards up to 30 days
        for _ in range(30):
            if self.is_trading_day(cur):
                return cur
            cur -= timedelta(days=1)
        raise ValueError(f"No trading session found within 30 days before {d}")

    def get_next_session(self, target_date: date | datetime) -> date:
        d = target_date if isinstance(target_date, date) and not isinstance(target_date, datetime) else self.to_ist(target_date).date()
        cur = d + timedelta(days=1)
        # Search forwards up to 30 days
        for _ in range(30):
            if self.is_trading_day(cur):
                return cur
            cur += timedelta(days=1)
        raise ValueError(f"No trading session found within 30 days after {d}")

    def is_settlement_window_open(self, now: datetime) -> bool:
        """True if current time on a trading day is >= 15:45 IST (daily candle settled).

        On weekends or exchange holidays, the previous session is already settled, so returns True.
        """
        now_ist = self.to_ist(now)
        current_date = now_ist.date()

        if not self.is_trading_day(current_date):
            return True

        settlement_dt = datetime.combine(current_date, SETTLEMENT_CAPTURE_TIME, tzinfo=IST)
        return now_ist >= settlement_dt

    def next_settlement_time(self, now: datetime) -> datetime:
        """Returns the next upcoming 15:45 IST settlement datetime."""
        now_ist = self.to_ist(now)
        current_date = now_ist.date()

        if self.is_trading_day(current_date):
            today_settle = datetime.combine(current_date, SETTLEMENT_CAPTURE_TIME, tzinfo=IST)
            if now_ist < today_settle:
                return today_settle

        # Otherwise next trading session at 15:45 IST
        next_sess = self.get_next_session(current_date)
        return datetime.combine(next_sess, SETTLEMENT_CAPTURE_TIME, tzinfo=IST)

    def time_until_settlement(self, now: datetime) -> timedelta:
        target = self.next_settlement_time(now)
        now_ist = self.to_ist(now)
        return max(timedelta(0), target - now_ist)
