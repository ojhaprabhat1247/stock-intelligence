from datetime import timedelta
import json
import numpy as np
import pandas as pd
import pytest
from app.technical_v2.bars import BarContract, eligible_bars, completed_weeks
from app.technical_v2.structure import pivots, zones, base, participation
from app.technical_v2.engine import analyze, trade_plan
from app.technical_v2.lifecycle import SetupLifecycle
from app.technical_v2.context import relative_strength, absolute_context
from app.technical_v2.adapter import build_record
from app.analysis.decision_engine import apply_decision_engine, _leadership_channel


@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr("app.technical_v2.bars.is_trading_day",lambda d,e:d.weekday()<5)
    monkeypatch.setattr("app.technical_v2.bars.get_special_session",lambda d,e:None)
    monkeypatch.setattr("app.technical_v2.bars.get_calendar",lambda e,y:{"verified":True})


def raw(rows=85,trend=.05,oscillation=2):
    i=np.arange(rows); close=100+trend*i+oscillation*np.sin(i*2*np.pi/11)
    return pd.DataFrame(dict(Open=close-.2,High=close+.8,Low=close-.8,Close=close,Volume=np.full(rows,10000.)),
        index=pd.bdate_range("2026-03-02",periods=rows))


def contract(data,**kwargs):
    return BarContract("1d",data.index[-1].normalize()+pd.Timedelta(hours=16),convention="SESSION_DATE",**kwargs)


def evaluate(data=None,market=None,sector=None):
    data=raw() if data is None else data
    return analyze("TEST",data,market,sector,contract(data))


def test_pivot_causal_availability():
    data=eligible_bars(raw(),contract(raw()))
    point=pivots(data)[0]
    index=point["index"]
    assert not any(p["pivot_at"]==point["pivot_at"] for p in pivots(data.iloc[:index+3]))
    assert point in pivots(data.iloc[:index+4])
    assert point["confirmed_at"]>point["pivot_at"]


def test_zones_merge_repeat_and_invalidate():
    r=raw(trend=0); data=eligible_bars(r,contract(r))
    found=zones(data,2)
    assert any(z["touches"]>=2 for z in found)
    assert any(z["kind"]=="SUPPORT" for z in found)
    assert found==zones(data,2)
    data.loc[data.index[-1],"Close"]=120
    assert any(z["invalidated"] for z in zones(data,2) if z["kind"]=="RESISTANCE")


def test_base_and_clear_trend():
    r=raw(trend=0); data=eligible_bars(r,contract(r))
    assert base(data,2)["state"] in {"BASE_FORMING","BASE_MATURE","TIGHTENING"}
    r=raw(trend=1,oscillation=0); data=eligible_bars(r,contract(r))
    assert base(data,2)["state"]=="NO_BASE"


def test_tightening_base():
    r=raw(40,trend=0)
    r.iloc[-10:,r.columns.get_loc("High")]=102
    r.iloc[-10:,r.columns.get_loc("Low")]=97.5
    r.iloc[-20:-10,r.columns.get_loc("High")]=[105,102.5]*5
    r.iloc[-20:-10,r.columns.get_loc("Low")]=95
    data=eligible_bars(r,contract(r))
    assert base(data,3)["contraction"]<.75
    assert base(data,3)["state"]=="TIGHTENING"


@pytest.mark.parametrize("volume,expected",[(0,"NO_VOLUME"),(20000,"EXPANDING"),(float("nan"),"UNAVAILABLE"),(2000000,"UNRELIABLE")])
def test_participation_reliability(volume,expected):
    r=raw(); r.loc[r.index[-1],"Volume"]=volume
    data=eligible_bars(r,contract(r)); result=participation(data)
    assert result["state"]==expected
    if volume==20000:
        assert result["rvol"]==2
        assert result["baseline"]==10000


def test_bearish_volume_spike_not_bullish():
    r=raw(); r.iloc[-1,r.columns.get_loc("Close")]=r.Close.iloc[-2]-1
    r.iloc[-1,r.columns.get_loc("Low")]=r.Close.iloc[-1]-.5
    r.loc[r.index[-1],"Volume"]=30000
    data=eligible_bars(r,contract(r))
    assert participation(data)["score"]<50


def origin():
    return dict(state="BASE_MATURE",high=100.,low=96.,start_at="2026-01-01",confirmed_at="2026-01-30")


def step(machine,day,close,high=None,low=None,volume=2.):
    return machine.step(dict(at=f"2026-03-{day:02}T15:30:00+05:30",close=close,
        high=high if high is not None else close+.1,low=low if low is not None else close-.1),
        origin(),2.,dict(rvol=volume,confidence=100.))


@pytest.mark.parametrize("close,high,volume,state",[
    (97,97.1,1,"BASE_FORMING"),(99,99.1,1,"BREAKOUT_APPROACHING"),
    (100,101,1,"BREAKOUT_ATTEMPT"),(101,101.1,1,"BREAKOUT_ATTEMPT"),
    (101,101.1,2,"BREAKOUT_CONFIRMED"),(107,107.1,2,"EXTENDED"),
    (95,95.1,1,"BREAKDOWN")])
def test_lifecycle_states(close,high,volume,state):
    assert step(SetupLifecycle("T"),2,close,high,volume=volume)["state"]==state


@pytest.mark.parametrize("close,low,state",[(100.2,99.8,"RETEST"),(102,101.5,"CONTINUATION"),(99,98.8,"FAILED_BREAKOUT"),(107,106,"EXTENDED"),(95,94,"BREAKDOWN")])
def test_post_breakout_states(close,low,state):
    machine=SetupLifecycle("T"); step(machine,2,101)
    assert step(machine,3,close,low=low)["state"]==state


def test_persistence_idempotency_and_boundary():
    machine=SetupLifecycle("T")
    first=step(machine,2,101,high=115)
    assert first["setup"]["boundary"]==100
    assert step(machine,2,101,high=115)==first
    restored=SetupLifecycle.restore(machine.snapshot())
    assert step(restored,3,102)==step(machine,3,102)
    with pytest.raises(ValueError,match="Revised"):
        step(machine,3,103)


def test_no_setup_without_base():
    machine=SetupLifecycle("T")
    result=machine.step(dict(at="2026-01-01",close=100,high=101,low=99),{"state":"NO_BASE"},2,dict(rvol=2,confidence=100))
    assert result["state"]=="NO_SETUP"


def test_weekly_incomplete_missing_and_holiday(monkeypatch):
    r=raw(40); data=eligible_bars(r,contract(r))
    full=completed_weeks(data,contract(r).evaluation_time)
    assert len(full)==8
    thursday=data.iloc[:-1]
    assert len(completed_weeks(thursday,thursday.bar_close_at.iloc[-1]))==7
    friday=data.index[-1].date()
    monkeypatch.setattr("app.technical_v2.bars.is_trading_day",lambda d,e:d.weekday()<5 and d!=friday)
    assert len(completed_weeks(thursday,thursday.bar_close_at.iloc[-1]))==8
    missing=data.drop(data.index[-3])
    assert len(completed_weeks(missing,contract(r).evaluation_time))==7


@pytest.mark.parametrize("rows",[12,35,85])
def test_new_listing_and_monotonic_survive(rows):
    result=evaluate(raw(rows,trend=.5,oscillation=0))
    assert result["discovery"]["retained"]
    assert result["technical"]["bias"]!="BEARISH"
    assert result["technical"]["rsi"] is None or result["technical"]["rsi"]>70


def test_engine_future_prefix_invariance_and_nonmutation():
    r=raw(90); copy=r.copy(deep=True); cutoff=contract(r.iloc[:80])
    a=analyze("T",r.iloc[:80],None,None,cutoff)
    b=analyze("T",r,None,None,cutoff)
    assert a==b
    pd.testing.assert_frame_equal(r,copy)


def test_rs_temporal_change_and_context():
    stock=eligible_bars(raw(trend=.5,oscillation=0),contract(raw()))
    bench=eligible_bars(raw(trend=-.1,oscillation=0),contract(raw()))
    rs=relative_strength(stock,bench)
    assert rs["periods"]["1M"]["change_5_sessions"] is not None
    assert rs["periods"]["1M"]["acceleration"] is not None
    assert absolute_context(bench)["state"]=="DOWNTREND"
    assert absolute_context(stock)["state"]=="UPTREND"


def test_leadership_unavailable_and_no_extra_channel():
    r=raw(); options={"bar_contract":dict(interval="1d",evaluation_time=contract(r).evaluation_time,convention="SESSION_DATE")}
    record=build_record("T",r,r,r,100000,1,"CLOSED",None,options)
    channel=_leadership_channel(record)
    assert channel.score is None and channel.confidence==0 and not channel.available
    final=apply_decision_engine(record)
    assert final["execution_status"]==final["decision_state"]
    assert final["discovery"]==record["discovery"]


@pytest.mark.parametrize("seconds,verified",[(0,True),(31,True),(0,False)])
def test_special_open_verified_quote(seconds,verified):
    r=raw(); at=contract(r).evaluation_time
    options=dict(bar_contract=dict(interval="1d",evaluation_time=at,convention="SESSION_DATE"),
        live_quote_at=at-pd.Timedelta(seconds=seconds),live_quote_verified=verified)
    if verified and seconds==0:
        result=build_record("T",r,None,None,100000,1,"SPECIAL_OPEN",110.,options)
        assert result["reference_price"]==110
    else:
        with pytest.raises(ValueError,match="quote"):
            build_record("T",r,None,None,100000,1,"SPECIAL_OPEN",110.,options)


def test_missing_volume_lowers_confidence():
    r=raw(); good=evaluate(r); r["Volume"]=float("nan"); missing=evaluate(r)
    assert missing["technical_score"]["confidence"]<good["technical_score"]["confidence"]
    assert missing["discovery"]["retained"]


def test_setup_trade_plan_cash_and_target_provenance():
    result=evaluate()
    result.update(atr=1.,lifecycle=dict(state="BREAKOUT_CONFIRMED",setup=dict(boundary=100.,support=97.,setup_id="x",created_at="a",expires_after_bars=60,bars_elapsed=1)))
    result["zones"]={"nearest_support":None,"nearest_resistance":None}
    result["weekly"]={"state":"SUPPORTIVE"}
    plan=trade_plan(result,100.5,100000,1)
    assert plan["status"]=="VALID"
    assert plan["position_value"]<=100000 and plan["actual_risk"]<=1000
    assert plan["entry_price"]==100.75
    assert plan["target1"]<plan["target2"]
    assert plan["target_methods"]["target1"]=="R_MULTIPLE"
    assert plan["target3"] is None
    assert trade_plan(result,105.,100000,1)["reason"]=="EXTENDED_DO_NOT_CHASE"
    result["weekly"]={"state":"CONFLICTING"}
    assert trade_plan(result,100.5,100000,1)["reason"]=="ADVERSE_MARKET_OR_HIGHER_TIMEFRAME_CONTEXT"
    result["weekly"]={"state":"UNAVAILABLE"}
    result["context"]["sector"]={"state":"DOWNTREND"}
    assert trade_plan(result,100.5,100000,1)["status"]!="VALID"


@pytest.mark.parametrize("acceleration,state",[(True,"STRENGTHENING"),(False,"WEAKENING")])
def test_momentum_histogram_temporal_change(acceleration,state):
    r=raw(60); i=np.arange(len(r))
    close=100+.03*i*i if acceleration else 100+2*i-.01*i*i
    r["Close"]=close; r["Open"]=close-.1; r["High"]=close+1; r["Low"]=close-1
    result=evaluate(r)
    momentum=result["families"]["MOMENTUM_ACCELERATION"]
    assert momentum["state"]==state
    assert (momentum["metrics"]["histogram_change_3"]>0)==acceleration
