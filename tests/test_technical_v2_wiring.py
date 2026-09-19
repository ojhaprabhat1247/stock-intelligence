from datetime import datetime
from types import SimpleNamespace
import pandas as pd
import pytest
from tests.test_technical_v2_engine import raw, calendar
from app.data.scan_data_builder import build_multi_stock_scan_inputs
from app.technical_v2.data_builder import build_input


def test_production_builder_retains_short_stock_without_sector(monkeypatch):
    import app.data.provider_router as router
    import app.data.scan_data_builder as builder
    frame=raw(25)
    routed=SimpleNamespace(data=frame,provider="YAHOO",latest_timestamp=frame.index[-1],fetched_at=datetime(2026,9,19))
    monkeypatch.setattr(router,"route_market_data",lambda *a,**k:routed)
    def benchmark(*args,**kwargs):
        raise ValueError("Unavailable benchmark")
    monkeypatch.setattr(builder,"_get_routed_benchmark",benchmark)
    monkeypatch.setattr("app.technical_v2.data_builder.get_market_session",lambda *a:"CLOSED")
    result=build_input("RELIANCE","1y","1d",datetime(2026,9,19),"YAHOO",None,{})
    assert len(result["stock_data"])==25
    assert result["market_data"] is None and result["sector_data"] is None
    assert result["technical_options"]["bar_contract"]["interval"]=="1d"


def test_duplicate_universe_inputs_not_duplicate_candidates(monkeypatch):
    import app.data.scan_data_builder as builder
    calls=[]
    def build(symbol,**kwargs):
        calls.append(symbol); return dict(symbol=symbol)
    monkeypatch.setattr(builder,"build_stock_scan_input",build)
    result=build_multi_stock_scan_inputs(["RELIANCE"," reliance ","TCS"],technical_version="V2")
    assert calls==["RELIANCE","TCS"]
    assert result["ready_count"]==2


@pytest.mark.parametrize("state",["OPEN","SPECIAL_OPEN"])
def test_builder_stale_live_quote_fails_closed(monkeypatch,state):
    import app.data.provider_router as router
    import app.data.scan_data_builder as builder
    frame=raw(25); now=pd.Timestamp("2026-09-15 10:30",tz="Asia/Kolkata")
    routed=SimpleNamespace(data=frame,provider="ANGEL_ONE",latest_timestamp=frame.index[-1],fetched_at=now)
    monkeypatch.setattr(router,"route_market_data",lambda *a,**k:routed)
    monkeypatch.setattr(builder,"_get_routed_benchmark",lambda *a,**k:routed)
    monkeypatch.setattr("app.technical_v2.data_builder.get_market_session",lambda *a:state)
    monkeypatch.setattr(router,"route_live_price",lambda *a,**k:SimpleNamespace(freshness_verified=True,
        exchange_timestamp=now-pd.Timedelta(seconds=31)))
    with pytest.raises(ValueError,match="stale"):
        build_input("RELIANCE","1y","1d",now,"ANGEL_ONE",None,{})
