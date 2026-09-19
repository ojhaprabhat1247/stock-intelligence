import pandas as pd
from math import isfinite
from app.technical_v2.bars import completed_weeks


def relative_strength(stock, benchmark):
    if benchmark is None or benchmark.empty:
        return {"periods":{}, "acceleration":"UNAVAILABLE", "reason":"BENCHMARK_UNAVAILABLE"}
    # Daily sessions align by exchange date, not provider-specific bar stamp.
    left=stock.Close.copy(); right=benchmark.Close.copy()
    left.index=left.index.normalize(); right.index=right.index.normalize()
    pair=pd.concat([left.rename("stock"),right.rename("benchmark")],axis=1,join="inner").dropna()
    periods={}
    def rs(end,window):
        current=pair.iloc[end]; old=pair.iloc[end-window]
        return 100*((current.stock/old.stock-1)-(current.benchmark/old.benchmark-1))
    for name, window in (("1M",21),("3M",63),("6M",126)):
        if len(pair)>window:
            value=rs(-1,window)
            change=rs(-1,window)-rs(-6,window) if len(pair)>window+5 else None
            previous=rs(-6,window)-rs(-11,window) if len(pair)>window+10 else None
            periods[name]=dict(lookback=window,relative_return=value,
                state="OUTPERFORMING" if value>0 else "UNDERPERFORMING" if value<0 else "EQUAL",
                change_5_sessions=change, acceleration=change-previous if previous is not None else None)
    recent=periods.get("1M",{})
    change=recent.get("change_5_sessions")
    acceleration="IMPROVING" if change is not None and change>0 else "WEAKENING" if change is not None and change<0 else "MIXED"
    return dict(periods=periods,acceleration=acceleration, temporal_basis="FIXED_21_SESSION_RS_CHANGE_OVER_5_SESSIONS",
        matched_rows=len(pair), rs_trend=change, rs_acceleration=recent.get("acceleration"))


def absolute_context(data):
    if data is None or len(data)<20:
        return dict(state="UNAVAILABLE", confidence=0.)
    ema=data.Close.ewm(span=20,adjust=False).mean()
    close=float(data.Close.iloc[-1]); slope=float(ema.iloc[-1]-ema.iloc[-6])
    state="UPTREND" if close>ema.iloc[-1] and slope>0 else "DOWNTREND" if close<ema.iloc[-1] and slope<0 else "TRANSITION"
    return dict(state=state, close=close, ema20=float(ema.iloc[-1]), slope_5=slope,
        confidence=min(100.,len(data)/50*100))


def weekly_context(data,as_of,exchange):
    weekly=completed_weeks(data,as_of,exchange)
    if len(weekly)<8:
        return dict(state="UNAVAILABLE",confidence=0.,completed_weeks=len(weekly),reason="NEED_8_COMPLETE_WEEKS")
    ema=weekly.Close.ewm(span=8,adjust=False).mean()
    state="SUPPORTIVE" if weekly.Close.iloc[-1]>ema.iloc[-1] and ema.iloc[-1]>ema.iloc[-3] else "CONFLICTING" if weekly.Close.iloc[-1]<ema.iloc[-1] and ema.iloc[-1]<ema.iloc[-3] else "MIXED"
    return dict(state=state,confidence=min(100.,len(weekly)/16*100),completed_weeks=len(weekly),
        last_completed_at=weekly.index[-1].isoformat(),ema8=float(ema.iloc[-1]))
