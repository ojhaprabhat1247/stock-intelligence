import pandas as pd
import pytest
from app.technical_v2.bars import BarContract, eligible_bars
from app.data.reference_price import get_reference_price
from app.analysis.risk_engine import calculate_position_size
from app.analysis.decision_engine import _technical_channel, _relative_strength_channel
from app.analysis.next_session_plan import build_next_session_plan


def bars():
    return pd.DataFrame(dict(Open=[100,101], High=[102,103], Low=[99,100],
        Close=[101,102], Volume=[100,200]), index=pd.to_datetime([
            "2026-09-15 10:25", "2026-09-15 10:30"]))


def test_completed_bar_boundary_and_no_mutation():
    data = bars(); copy = data.copy()
    result = eligible_bars(data, BarContract("5m", "2026-09-15 10:30"))
    assert len(result) == 1
    assert result.Close.iloc[-1] == 101
    pd.testing.assert_frame_equal(data, copy)
    assert len(eligible_bars(data, BarContract("5m", "2026-09-15 10:35"))) == 2


def test_future_ohlc_cannot_change_asof():
    data = bars(); data.iloc[1, data.columns.get_loc("Close")] = float("nan")
    a = eligible_bars(bars(), BarContract("5m", "2026-09-15 10:30"))
    b = eligible_bars(data, BarContract("5m", "2026-09-15 10:30"))
    pd.testing.assert_frame_equal(a, b)


def test_duplicates():
    data = bars().iloc[:1]
    contract = BarContract("5m", "2026-09-15 10:30")
    assert len(eligible_bars(pd.concat([data, data]), contract)) == 1
    other = data.copy(); other["Close"] = 100
    with pytest.raises(ValueError, match="Conflicting"):
        eligible_bars(pd.concat([data, other]), contract)


def test_strict_replay_requires_observed_versions():
    with pytest.raises(ValueError, match="versioned"):
        eligible_bars(bars(), BarContract("5m", "2026-09-15 10:35", mode="STRICT_REPLAY"))


def test_special_open_and_cash_cap():
    assert get_reference_price(pd.DataFrame({"Close":[100]}), "SPECIAL_OPEN",120)["price"] == 120
    with pytest.raises(ValueError):
        get_reference_price(pd.DataFrame({"Close":[100]}), "SPECIAL_OPEN")
    result = calculate_position_size(100000, 1, 100, 99.25)
    assert result["quantity"] == 1000
    assert result["position_value"] <= 100000
    assert result["actual_risk"] <= 1000


@pytest.mark.parametrize("quality", ["WEAK", "MODERATE", "STRONG"])
def test_bearish_direction(quality):
    assert _technical_channel({"technical":{"bias":"BEARISH","quality":quality}}).score < 50


def test_weakening_consumed():
    state = {"periods":{"1M":{"relative_return":1,"state":"OUTPERFORMING"}},"acceleration":"WEAKENING"}
    a = _relative_strength_channel("MARKET_RS",state).score
    state["acceleration"] = "MIXED"
    assert _relative_strength_channel("MARKET_RS",state).score == a + 8


@pytest.mark.parametrize("session",["CLOSED","CLOSED_WEEKEND","CLOSED_HOLIDAY","SPECIAL_CLOSED"])
def test_final_block_authority(session):
    plan = build_next_session_plan({"symbol":"X","market_session":session,
        "decision":"QUALIFIED","decision_state":"BLOCK"})
    assert plan["plan_state"] == "BLOCK"


def test_end_stamped_shortened_last_hour():
    data=bars().iloc[:1].copy()
    data.index=pd.to_datetime(["2026-09-15 15:30"])
    result=eligible_bars(data,BarContract("1h","2026-09-15 15:30",convention="END"))
    assert result.bar_open_at.iloc[0].hour==15
    assert result.bar_open_at.iloc[0].minute==15


def test_strict_duplicate_observations_are_order_independent():
    data=bars().iloc[:1].copy()
    data["available_at"]="2026-09-15 10:31"
    data["observed_at"]="2026-09-15 10:30"
    other=data.copy(); other["observed_at"]="2026-09-15 10:30:30"
    c=BarContract("5m","2026-09-15 10:35",mode="STRICT_REPLAY")
    pd.testing.assert_frame_equal(eligible_bars(pd.concat([data,other]),c),
        eligible_bars(pd.concat([other,data]),c))
