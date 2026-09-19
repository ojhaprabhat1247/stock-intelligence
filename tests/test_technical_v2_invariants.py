from datetime import timedelta
from unittest.mock import patch
import json
import pandas as pd
import pytest
from tests.test_technical_v2_engine import raw, contract, calendar, origin, step
from app.technical_v2.engine import analyze, trade_plan
from app.technical_v2.bars import eligible_bars, BarContract
from app.technical_v2.lifecycle import SetupLifecycle
from app.technical_v2.outputs import execution_buckets
from app.analysis.next_session_plan import build_next_session_plans
from app.analysis.decision_engine import apply_decision_engine, HORIZON_WEIGHTS
from app.technical_v2.adapter import build_record
from app.technical_v2.structure import zones


def test_batch_equals_incremental_checkpoint_and_repeat():
    r=raw(35); checkpoint=None
    for count in range(20,36):
        incremental=analyze("T",r.iloc[:count],None,None,contract(r.iloc[:count]),checkpoint)
        checkpoint=incremental["lifecycle_checkpoint"]
    batch=analyze("T",r,None,None,contract(r))
    assert incremental==batch
    assert analyze("T",r,None,None,contract(r),checkpoint)==batch


def test_checkpoint_revision_identity_and_future_rejected():
    r=raw(30); result=analyze("T",r,None,None,contract(r)); checkpoint=result["lifecycle_checkpoint"]
    revised=r.copy(); revised.iloc[0,revised.columns.get_loc("Volume")]+=1
    with pytest.raises(ValueError,match="revision"):
        analyze("T",revised,None,None,contract(r),checkpoint)
    with pytest.raises(ValueError,match="identity"):
        analyze("OTHER",r,None,None,contract(r),checkpoint)
    with pytest.raises(ValueError,match="future"):
        analyze("T",r.iloc[:-1],None,None,contract(r.iloc[:-1]),checkpoint)


def test_checkpoint_cannot_reuse_stale_setup_with_short_continuation():
    r=raw(45)
    prior=analyze("T",r.iloc[:30],None,None,contract(r.iloc[:30]))
    with pytest.raises(ValueError,match="20 preceding"):
        analyze("T",r.iloc[-19:],None,None,contract(r),prior["lifecycle_checkpoint"])


def test_engine_permutation_identical_duplicates_and_invalid_core():
    r=raw(30)
    a=analyze("T",r,None,None,contract(r))
    shuffled=pd.concat([r,r.iloc[:2]]).sample(frac=1,random_state=17)
    assert analyze("T",shuffled,None,None,contract(r))==a
    bad=r.copy(); bad.iloc[-1,bad.columns.get_loc("High")]=1
    with pytest.raises(ValueError,match="High"):
        analyze("T",bad,None,None,contract(r))


def test_strict_versions_selected_asof_not_latest_download():
    r=raw(6); at=contract(r).evaluation_time
    r["observed_at"]=[d+pd.Timedelta(hours=15,minutes=31) for d in r.index]
    r["available_at"]=r.observed_at
    revision=r.iloc[-1:].copy(); revision["Close"]-=.1
    revision["observed_at"]=at+pd.Timedelta(days=1); revision["available_at"]=revision.observed_at
    c=contract(r,mode="STRICT_REPLAY")
    expected=eligible_bars(r,c)
    pd.testing.assert_frame_equal(eligible_bars(pd.concat([revision,r]),c),expected)


def test_intraday_never_uses_monthly_rs_or_executes():
    r=raw(35); r.index=pd.date_range("2026-03-02 09:15",periods=35,freq="5min")
    c=BarContract("5m","2026-03-02 12:10")
    result=analyze("T",r,r,r,c)
    assert result["market_rs"]["periods"]=={}
    assert result["weekly"]["state"]=="UNAVAILABLE"
    assert trade_plan(result,100,100000,1)["reason"]=="INTRADAY_STRATEGY_NOT_IMPLEMENTED"


def test_final_block_all_execution_surfaces():
    r=raw(30); c=contract(r)
    options={"bar_contract":dict(interval="1d",evaluation_time=c.evaluation_time,convention="SESSION_DATE")}
    record=build_record("T",r,None,None,100000,1,"CLOSED",None,options)
    record.update(decision="QUALIFIED",data_status="STALE")
    final=apply_decision_engine(record)
    assert final["execution_status"]==final["decision_state"]=="BLOCK"
    buckets=execution_buckets([final,final])
    assert len(buckets["blocked"])==1 and not buckets["ready"]
    plans=build_next_session_plans([final])
    assert plans["blocked_count"]==1 and plans["ready_count"]==0


def test_missing_sector_reduces_discovery_coverage_without_removal():
    r=raw(35,trend=.5,oscillation=0); b=raw(35,trend=.05,oscillation=0)
    full=analyze("T",r,b,b,contract(r)); missing=analyze("T",r,b,None,contract(r))
    assert missing["discovery"]["retained"]
    assert missing["discovery"]["coverage"]<full["discovery"]["coverage"]
    assert missing["sector_rs"]["periods"]=={}


def test_setup_expiry_resets_identity():
    m=SetupLifecycle("T"); first=step(m,1,99)["setup"]["setup_id"]
    for i in range(1,63):
        at=(pd.Timestamp("2026-03-01")+pd.Timedelta(days=i)).isoformat()
        b={**origin(),"start_at":at,"confirmed_at":at}
        m.step(dict(at=at,close=99,high=99.1,low=98.9),b,2,dict(rvol=1,confidence=100))
    assert any(t["state"]=="EXPIRED" for t in m.transitions)
    assert m.setup["setup_id"]!=first


def test_frozen_boundary_ignores_new_competing_base():
    m=SetupLifecycle("T"); step(m,1,99)
    m.step(dict(at="2026-03-02",close=101,high=130,low=100),
        {**origin(),"high":130},2,dict(rvol=2,confidence=100))
    assert m.setup["boundary"]==100


def test_weekly_missing_changes_confidence_only(monkeypatch):
    r=raw(85)
    known=analyze("T",r,None,None,contract(r))
    monkeypatch.setattr("app.technical_v2.bars.get_calendar",lambda e,y:None)
    unknown=analyze("T",r,None,None,contract(r))
    assert unknown["weekly"]["state"]=="UNAVAILABLE"
    assert unknown["technical_score"]["confidence"]<known["technical_score"]["confidence"]
    assert unknown["technical_score"]["score"]==known["technical_score"]["score"]


def test_weights_remain_reserved():
    assert HORIZON_WEIGHTS["SHORT_TERM"]["LEADERSHIP"]==.15
    assert HORIZON_WEIGHTS["MEDIUM_TERM"]["LEADERSHIP"]==.12
    assert HORIZON_WEIGHTS["LONG_TERM"]["LEADERSHIP"]==.07


def test_explicit_past_calendar_upper_bound_and_strict_rejection(monkeypatch):
    r=raw(6)
    monkeypatch.setattr("app.technical_v2.bars.get_calendar",lambda e,y:None)
    monkeypatch.setattr("app.technical_v2.bars.session_bounds",lambda *args:(_ for _ in ()).throw(ValueError("Calendar unavailable")))
    c=BarContract("1d",r.index[-1]+pd.Timedelta(days=2),convention="SESSION_DATE",calendar_policy="CONSERVATIVE_PAST_DAILY")
    result=eligible_bars(r,c)
    assert len(result)==6
    assert len(result.attrs["conservative_close_upper_bound_dates"])==6
    assert all(result.bar_close_at == result.bar_open_at+pd.Timedelta(days=1))
    with pytest.raises(ValueError,match="Calendar"):
        eligible_bars(r,BarContract("1d",c.evaluation_time,convention="SESSION_DATE",mode="STRICT_REPLAY",calendar_policy="CONSERVATIVE_PAST_DAILY"))


def test_negative_optional_volume_is_unavailable():
    r=raw(30); r["Volume"]=-1
    result=analyze("T",r,None,None,contract(r))
    assert result["families"]["VOLUME_PARTICIPATION"]["state"]=="UNAVAILABLE"


def test_older_revision_never_backdates_transition_availability():
    r=raw(30); at=contract(r).evaluation_time
    r["observed_at"]=[d+pd.Timedelta(hours=15,minutes=31) for d in r.index]
    r["available_at"]=r.observed_at
    r.iloc[5,r.columns.get_loc("observed_at")]=at
    r.iloc[5,r.columns.get_loc("available_at")]=at
    result=analyze("T",r,None,None,contract(r,mode="STRICT_REPLAY"))
    assert result["lifecycle"]["transitions"]
    for event in result["lifecycle"]["transitions"]:
        assert pd.Timestamp(event["available_at"])>=pd.Timestamp(at).tz_localize("Asia/Kolkata")


def test_live_zone_invalidation_uses_event_order_not_download_time():
    r=raw(85,trend=0); c=contract(r,mode="LIVE")
    data=eligible_bars(r,c)
    data.loc[data.index[-1],"Close"]=120
    assert data.available_at.nunique()==1
    assert any(z["invalidated"] for z in zones(data,2) if z["kind"]=="RESISTANCE")


def test_missing_volume_does_not_override_failed_breakout():
    r=raw(30); result=analyze("T",r,None,None,contract(r))
    result["lifecycle"]={"state":"FAILED_BREAKOUT","setup":dict(boundary=100,support=96,
        setup_id="T",created_at="a",expires_after_bars=60,bars_elapsed=2)}
    result["families"]["VOLUME_PARTICIPATION"]["metrics"]={}
    assert trade_plan(result,99,100000,1)["execution_state"]=="AVOID"


def test_v2_leadership_has_zero_effective_coefficient():
    r=raw(35); c=contract(r)
    record=build_record("T",r,r,r,100000,1,"CLOSED",None,
        {"bar_contract":dict(interval="1d",evaluation_time=c.evaluation_time,convention="SESSION_DATE")})
    out=apply_decision_engine(record)
    for forecast in out["forecasts"].values():
        audit=forecast["channel_audit"]["LEADERSHIP"]
        assert audit["raw_score_coefficient"]==0
        assert audit["coverage_contribution"]==0
