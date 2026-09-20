from dataclasses import asdict, replace
import numpy as np
import pandas as pd
import pytest

from app.analysis.sector_rotation import analyze_sector_rotation, RotationPolicy
from app.analysis.sector_rotation.adapter import sector_evidence
from app.discovery.evidence import rs_evidence
from app.discovery.models import EvidenceFamily
from app.technical_v2.bars import BarContract
from app.technical_v2.context import relative_strength


NOW = pd.Timestamp("2026-09-19 16:00", tz="Asia/Kolkata")


@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr("app.technical_v2.bars.is_trading_day", lambda d, e: d.weekday() < 5)
    monkeypatch.setattr("app.technical_v2.bars.get_special_session", lambda d, e: None)
    monkeypatch.setattr("app.technical_v2.bars.get_calendar", lambda e, y: {"verified": True})


def frame(rate=0.001, rows=160, last_rate=None):
    steps = np.full(rows, rate)
    if last_rate is not None:
        steps[-5:] = last_rate
    close = 100 * np.exp(np.cumsum(steps))
    return pd.DataFrame(dict(Open=close, High=close + 1, Low=close - 1, Close=close,
                            Volume=np.full(rows, 10000)),
                        index=pd.bdate_range(end="2026-09-18", periods=rows))


def contract(**options):
    return BarContract("1d", NOW, convention="SESSION_DATE", **options)


@pytest.mark.parametrize("rate,last_rate,expected", [
    (0.003, None, "LEADING"), (-0.003, None, "LAGGING"),
    (-0.003, 0.003, "IMPROVING"), (0.003, -0.003, "WEAKENING"),
    (0.0, None, "NEUTRAL"),
])
def test_rotation_states(rate, last_rate, expected):
    result = analyze_sector_rotation("IT", frame(rate, last_rate=last_rate), frame(0), contract())
    assert result.state == expected
    assert result.coverage == result.confidence == 100
    assert result.breadth_status == "UNAVAILABLE_NO_VERIFIED_CONSTITUENTS"
    assert result.execution_authority is False


@pytest.mark.parametrize("rows,coverage", [(6, 0), (21, 0), (22, 100 / 3), (64, 200 / 3), (127, 100)])
def test_partial_history_and_horizon_endpoints(rows, coverage):
    result = analyze_sector_rotation("IT", frame(0.003, rows), frame(0, rows), contract())
    assert result.coverage == pytest.approx(coverage)
    assert (result.state == "UNAVAILABLE") == (coverage == 0)


def test_reuses_v2_rs_without_horizon_slope_substitution():
    sector, market = frame(0.003, last_rate=-0.003), frame(0)
    reference = relative_strength(sector, market)
    result = analyze_sector_rotation("IT", sector, market, contract())
    for name, values in result.periods.items():
        assert values["relative_return"] == reference["periods"][name]["relative_return"]
        assert values["sector_return"] - values["benchmark_return"] == pytest.approx(values["relative_return"])
    assert result.rs_trend == reference["rs_trend"]


def test_future_rows_do_not_change_same_as_of_result():
    sector, market = frame(0.003), frame(0)
    expected = analyze_sector_rotation("IT", sector, market, contract())
    future = pd.DataFrame({"Open": [-1], "High": [-1], "Low": [-1], "Close": [-1], "Volume": [-1]},
                          index=pd.DatetimeIndex(["2026-09-21"]))
    actual = analyze_sector_rotation("IT", pd.concat([sector, future]), pd.concat([market, future]), contract())
    assert actual == expected
    assert analyze_sector_rotation("IT", sector, market, contract()) == expected


def test_missing_invalid_stale_data_is_unavailable():
    assert analyze_sector_rotation("IT", None, frame(), contract()).state == "UNAVAILABLE"
    invalid = frame()
    invalid.iloc[-1, invalid.columns.get_loc("Close")] = -1
    assert analyze_sector_rotation("IT", invalid, frame(), contract()).state == "UNAVAILABLE"
    assert analyze_sector_rotation("IT", frame().iloc[:-1], frame().iloc[:-1], contract()).state == "UNAVAILABLE"


def test_strict_replay_requires_verified_bar_availability():
    result = analyze_sector_rotation("IT", frame(), frame(), contract(mode="STRICT_REPLAY"))
    assert result.state == "UNAVAILABLE"
    assert "versioned observation" in result.reason


def test_sector_context_does_not_duplicate_or_rescue_sector_vote():
    rs = relative_strength(frame(0.003), frame(0))
    rotation = asdict(analyze_sector_rotation("IT", frame(0.003), frame(0), contract()))
    expected = rs_evidence(rs, EvidenceFamily.SECTOR_RS)
    actual = sector_evidence({"sector_rs": rs, "sector_rotation": rotation})
    assert (actual.score, actual.confidence, actual.quality) == (expected.score, expected.confidence, expected.quality)
    assert actual.details["rotation_directional_weight"] == 0
    missing = sector_evidence({"sector_rotation": rotation})
    assert missing.score is None and missing.confidence == 0


def test_rotation_does_not_change_discovery_lane_results():
    from copy import deepcopy
    from tests.test_discovery_runner_integration import _record, NOW as discovery_now
    from app.discovery.integration import build_discovery_candidate
    from app.discovery.engine import DiscoveryEngine
    from app.discovery.models import DiscoveryLane
    original = _record()
    enriched = deepcopy(original)
    enriched['sector_rotation'] = asdict(analyze_sector_rotation('IT', frame(.003), frame(0), contract()))
    a = build_discovery_candidate(original, evaluation_time=discovery_now)
    b = build_discovery_candidate(enriched, evaluation_time=discovery_now)
    assert len(a.evidence) == len(b.evidence)
    assert sum(e.family == EvidenceFamily.SECTOR_RS for e in b.evidence) == 1
    for lane in DiscoveryLane:
        left, right = DiscoveryEngine().evaluate(a, lane=lane), DiscoveryEngine().evaluate(b, lane=lane)
        assert (left.score, left.confidence, left.coverage, left.state) == (
            right.score, right.confidence, right.coverage, right.state)


def test_uncompleted_same_day_bar_does_not_enter_rotation():
    later = frame(.003)
    market = frame(0)
    c = replace(contract(), evaluation_time=pd.Timestamp('2026-09-18 10:00', tz='Asia/Kolkata'))
    assert analyze_sector_rotation('IT', later, market, c) == analyze_sector_rotation(
        'IT', later.iloc[:-1], market.iloc[:-1], c)
