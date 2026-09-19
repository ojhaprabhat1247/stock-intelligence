"""Explicit candle availability. Research assumptions never imply observed replay."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta
import pandas as pd
from app.data.calendar_service import get_special_session, is_trading_day, get_calendar
from app.data.data_quality import normalize_ohlcv

MINUTES = {"1m": 1, "3m": 3, "5m": 5, "10m": 10, "15m": 15, "30m": 30, "1h": 60}
IST = "Asia/Kolkata"


def timestamp(value):
    value = pd.Timestamp(value)
    if pd.isna(value):
        raise ValueError("Invalid timestamp")
    return value.tz_localize(IST) if value.tzinfo is None else value.tz_convert(IST)


def session_bounds(day, exchange="NSE"):
    special = get_special_session(day, exchange)
    if special:
        if not special.get("open_time") or not special.get("close_time"):
            raise ValueError("Unscheduled special session")
        start = time.fromisoformat(special["open_time"])
        end = time.fromisoformat(special["close_time"])
    else:
        if not is_trading_day(day, exchange):
            raise ValueError(f"Candle on non-trading session: {day}")
        start, end = time(9, 15), time(15, 30)
    return timestamp(datetime.combine(day, start)), timestamp(datetime.combine(day, end))


@dataclass(frozen=True)
class BarContract:
    interval: str
    evaluation_time: object
    convention: str = "START"
    mode: str = "RESEARCH_REPLAY"
    exchange: str = "NSE"
    provider: str = "EXPLICIT_INPUT"
    calendar_policy: str = "REQUIRE_VERIFIED"

    def __post_init__(self):
        if self.interval not in {"1d", *MINUTES}:
            raise ValueError("Unsupported interval")
        if self.convention not in {"START", "END", "SESSION_DATE"}:
            raise ValueError("Unknown provider timestamp convention")
        if self.interval == "1d" and self.convention != "SESSION_DATE":
            raise ValueError("Daily candles require SESSION_DATE convention")
        if self.interval != "1d" and self.convention == "SESSION_DATE":
            raise ValueError("Intraday requires START or END convention")
        if self.mode not in {"LIVE", "RESEARCH_REPLAY", "STRICT_REPLAY"}:
            raise ValueError("Unknown replay mode")
        if self.calendar_policy not in {"REQUIRE_VERIFIED", "CONSERVATIVE_PAST_DAILY"}:
            raise ValueError("Unknown calendar policy")
        timestamp(self.evaluation_time)


def eligible_bars(data, contract):
    """Filter before validating values so unavailable future rows cannot change history.

    STRICT_REPLAY requires versioned observed_at/available_at on every row.
    Multiple versions are selected as-of, never by input order.
    """
    if not isinstance(data, pd.DataFrame) or not isinstance(data.index, pd.DatetimeIndex):
        raise ValueError("Timestamped OHLCV required")
    frame = data.copy(deep=True)
    cutoff = timestamp(contract.evaluation_time)
    opens, closes, conservative_dates = [], [], []
    for raw in frame.index:
        stamp = timestamp(raw)
        # Future sessions are ineligible without consulting their calendar.
        if stamp.date() > cutoff.date() or (contract.interval != "1d" and stamp > cutoff):
            opens.append(stamp); closes.append(stamp)
            continue
        if (contract.interval == "1d" and stamp.date() < cutoff.date()
                and contract.calendar_policy == "CONSERVATIVE_PAST_DAILY"
                and contract.mode != "STRICT_REPLAY"
                and get_calendar(contract.exchange, stamp.year) is None):
            # A past exchange-date candle is certainly no longer forming after
            # that date ends. This is an explicit conservative upper bound, NOT
            # a claim to know the missing calendar's actual session close.
            start = stamp.normalize()
            end = start + pd.Timedelta(days=1)
            conservative_dates.append(stamp.date().isoformat())
        else:
            start, end = session_bounds(stamp.date(), contract.exchange)
        if contract.interval == "1d":
            op, cl = start, end
        elif contract.convention == "START":
            op, cl = stamp, min(stamp + pd.Timedelta(minutes=MINUTES[contract.interval]), end)
        else:
            cl, op = stamp, max(stamp - pd.Timedelta(minutes=MINUTES[contract.interval]), start)
            if cl == end:
                duration=pd.Timedelta(minutes=MINUTES[contract.interval])
                op=start+((cl-start-pd.Timedelta(microseconds=1))//duration)*duration
        if op < start or cl > end or cl <= op:
            raise ValueError("Candle outside session")
        opens.append(op); closes.append(cl)
    frame["bar_open_at"], frame["bar_close_at"] = opens, closes
    frame = frame.loc[frame.bar_close_at <= cutoff].copy()
    if contract.mode == "STRICT_REPLAY":
        if not {"observed_at", "available_at"}.issubset(frame.columns):
            raise ValueError("Strict replay requires versioned observation and availability")
        for field in ("observed_at", "available_at"):
            frame[field] = frame[field].map(timestamp)
        frame = frame.loc[(frame.observed_at <= cutoff) & (frame.available_at <= cutoff)].copy()
        if ((frame.available_at < frame.bar_close_at) | (frame.available_at < frame.observed_at)).any():
            raise ValueError("Availability precedes completion/observation")
        frame = frame.sort_values(["available_at","observed_at"], ascending=[True,False], kind="stable")
        # Only latest eligible revision per bar; equal-version conflicts fail below.
        latest = frame.groupby("bar_open_at").available_at.transform("max")
        frame = frame.loc[frame.available_at == latest]
        basis = "OBSERVED_VERSIONED"
    else:
        frame["observed_at"] = cutoff if contract.mode == "LIVE" else pd.NaT
        frame["available_at"] = cutoff if contract.mode == "LIVE" else frame.bar_close_at
        basis = "LIVE_OBSERVATION" if contract.mode == "LIVE" else "ASSUMED_AT_BAR_CLOSE"
    frame.index = pd.DatetimeIndex(frame.bar_open_at)
    values = ["Open", "High", "Low", "Close", "Volume"]
    if "Volume" not in frame:
        frame["Volume"] = float("nan")
    if not set(values).issubset(frame.columns):
        raise ValueError("Missing core OHLC")
    for _, group in frame.groupby(level=0):
        if len(group[values].drop_duplicates()) > 1:
            raise ValueError("Conflicting duplicate candles")
    frame = frame.loc[~frame.index.duplicated()].sort_index()
    if frame.empty:
        raise ValueError("No eligible completed candles")
    # Invalid optional participation is unavailable, not invalid core price.
    frame["Volume"] = pd.to_numeric(frame["Volume"], errors="coerce")
    frame.loc[frame.Volume < 0, "Volume"] = float("nan")
    normalized = normalize_ohlcv(frame, contract.provider)
    if len(normalized) != len(frame):
        raise ValueError("Invalid core OHLC must not be silently dropped")
    for col in values:
        frame[col] = normalized[col].astype(float)
    frame["completed"] = True
    frame.attrs.update(interval=contract.interval, as_of=cutoff.isoformat(),
        availability_basis=basis, provider=contract.provider, convention=contract.convention,
        calendar_policy=contract.calendar_policy,
        conservative_close_upper_bound_dates=sorted(set(conservative_dates)))
    return frame


def completed_weeks(daily, as_of, exchange="NSE"):
    """Only calendar-complete weeks with every expected session present."""
    cutoff = timestamp(as_of)
    rows = []
    for _, group in daily.groupby(daily.index.tz_localize(None).to_period("W-SUN")):
        monday = group.index[0].date() - timedelta(days=group.index[0].weekday())
        days = [monday + timedelta(days=i) for i in range(7)]
        if any(get_calendar(exchange, d.year) is None for d in days):
            continue
        expected = [d for d in days if is_trading_day(d, exchange)]
        if not expected or session_bounds(expected[-1], exchange)[1] > cutoff:
            continue
        if set(group.index.date) != set(expected):
            continue
        rows.append(dict(at=session_bounds(expected[-1], exchange)[1],
            Open=group.Open.iloc[0], High=group.High.max(), Low=group.Low.min(),
            Close=group.Close.iloc[-1], Volume=group.Volume.sum(min_count=1)))
    return pd.DataFrame(rows).set_index("at") if rows else pd.DataFrame()
