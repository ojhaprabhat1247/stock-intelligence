from copy import deepcopy
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd
import pytest

from app.backtesting.archives import BarArchive, FeatureArchive, prepare_context, universe_at, ArchiveError
from app.backtesting.models import (ReplayRequest, ReplaySnapshot, UniverseMode, MembershipSnapshot,
    EvaluationWindow, TimeSplit, WalkForwardFold, validate_folds, canonical, utc)
from app.backtesting.replay import replay
from app.backtesting.runner import run_backtest
from app.backtesting.labels import OutcomeStore
from app.backtesting.storage import RunStorage, load_context, load_bar_archive
from app.fundamentals.models import FinancialPeriod, FundamentalHistory


@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr("app.technical_v2.bars.is_trading_day", lambda d, e: d.weekday() < 5)
    monkeypatch.setattr("app.technical_v2.bars.get_special_session", lambda d, e: None)
    monkeypatch.setattr("app.technical_v2.bars.get_calendar", lambda e, y: {
        "verified": True, "verified_at": "2025-01-01T00:00:00+00:00", "source": "SYNTHETIC_CALENDAR"})
    monkeypatch.setattr("app.backtesting.labels.is_trading_day", lambda d, e: d.weekday() < 5)


def bars(count=100, trend=.1):
    i = np.arange(count)
    close = 100 + trend * i + np.sin(i / 3)
    index = pd.bdate_range("2026-01-01", periods=count)
    observed = index.tz_localize("Asia/Kolkata") + pd.Timedelta(hours=15, minutes=31)
    return pd.DataFrame({"Open": close - .1, "High": close + 1, "Low": close - 1,
        "Close": close, "Volume": 10000., "observed_at": observed, "available_at": observed}, index=index)


def archive(symbol="TEST", frame=None, **changes):
    return BarArchive.from_frame(symbol, bars() if frame is None else frame, source="SYNTHETIC_FIXTURE",
        version="fixture-v1", revision_status="VERIFIED_ARCHIVED_VERSIONS",
        price_basis="SYNTHETIC_COMPARABLE", comparable_prices_verified=True, **changes)


def request(symbols=("TEST",), index=65, **changes):
    at = (bars().index[index].tz_localize("Asia/Kolkata") + pd.Timedelta(hours=16)).to_pydatetime()
    return ReplayRequest("fixture", symbols, (at,), **changes)


def context(req=None, store=None):
    req = req or request()
    return prepare_context(req, "TEST", req.evaluation_times[0], store or FeatureArchive((archive(), archive("^NSEI"))))


def snapshot(req=None, store=None):
    result = replay(context(req, store))
    assert result.snapshot is not None, result.failures
    return result.snapshot


def financials():
    def period(year, revenue):
        at = datetime(year, 4, 30, tzinfo=timezone.utc)
        return FinancialPeriod(f"FY{year}", revenue=revenue, pat=revenue / 10, eps=10.,
            cfo=revenue / 9, capex=2., total_equity=100., total_debt=10., metadata={
                "period_start": f"{year - 1}-04-01", "period_end": f"{year}-03-31",
                "available_at": at, "observed_at": at, "availability_basis": "VERIFIED_PUBLICATION",
                "source_url": "https://example.test/archived-filing", "currency": "INR",
                "reporting_basis": "CONSOLIDATED", "historical_version_available": True,
                "revision_id": f"FY{year}-original"})
    return FundamentalHistory("TEST", (period(2024, 100.), period(2025, 120.)), source="SYNTHETIC_ARCHIVED_FILINGS")


def test_future_candle_and_revision_cannot_change_frozen_snapshot():
    frame = bars()
    expected = snapshot()
    frame.loc[frame.index[66]:, ["Open", "High", "Low", "Close"]] = 1e9
    revision = frame.iloc[[30]].copy()
    revision.loc[:, ["Open", "High", "Low", "Close"]] = 999.
    revision["available_at"] = request().evaluation_times[0] + timedelta(days=1)
    actual = snapshot(store=FeatureArchive((archive(frame=pd.concat([frame, revision])), archive("^NSEI"))))
    assert actual == expected


def test_incomplete_daily_candle_excluded():
    req = request()
    morning = req.evaluation_times[0] - timedelta(hours=2)
    req = replace(req, evaluation_times=(morning,))
    value = snapshot(req).payload()
    assert utc(value["reference"]["as_of"]).date() < morning.date()
    assert value["market_data_endpoint"]["stock"]["bar_count"] == 65


def test_same_asof_deterministic_and_input_order_invariant():
    expected = snapshot()
    shuffled = bars().sample(frac=1, random_state=42)
    assert snapshot(store=FeatureArchive((archive("^NSEI", shuffled), archive(frame=shuffled)))) == expected
    assert snapshot() == expected


def test_eligible_revision_selected_and_equal_version_conflict_rejected():
    frame = bars()
    revision = frame.iloc[[30]].copy()
    revision.loc[:, ["Open", "High", "Low", "Close"]] *= 1.1
    revision["available_at"] = request().evaluation_times[0] - timedelta(days=1)
    full = pd.concat([frame, revision])
    assert snapshot(store=FeatureArchive((archive(frame=full), archive("^NSEI")))) != snapshot()
    revision["available_at"] = frame.iloc[30].available_at
    with pytest.raises(ValueError, match="Conflicting duplicate"):
        context(store=FeatureArchive((archive(frame=pd.concat([frame, revision])),)))


@pytest.mark.parametrize("failure", ["CURRENT_VINTAGE", "NO_CLOCKS", "NAIVE_CLOCKS"])
def test_unversioned_or_unproven_market_data_fail_closed(failure):
    item = archive()
    if failure == "CURRENT_VINTAGE":
        item = replace(item, revision_status="CURRENT_RETRIEVAL_ONLY")
    else:
        frame = bars()
        if failure == "NO_CLOCKS":
            frame = frame.drop(columns=["observed_at", "available_at"])
        else:
            frame["observed_at"] = frame.observed_at.dt.tz_localize(None)
        item = archive(frame=frame)
    with pytest.raises(ArchiveError):
        context(store=FeatureArchive((item,)))


def test_future_fundamental_disclosure_and_restatement_excluded():
    h = financials()
    store = FeatureArchive((archive(), archive("^NSEI")), fundamentals=(h,))
    expected = snapshot(store=store)
    latest = h.annual[-1]
    future = replace(latest, revenue=1e9, metadata={**latest.metadata,
        "available_at": request().evaluation_times[0] + timedelta(days=1), "revision_id": "future-restatement"})
    changed = FeatureArchive((archive(), archive("^NSEI")), fundamentals=(replace(h, annual=h.annual + (future,)),))
    assert snapshot(store=changed) == expected
    assert expected.payload()["fundamental_period_ids"] == ["FY2024", "FY2025"]
    assert expected.payload()["fundamental"]["status"] == "AVAILABLE"


def test_latest_fundamentals_cannot_leak_backward_without_archive_proof():
    h = financials()
    h = replace(h, annual=tuple(replace(p, metadata={k: v for k, v in p.metadata.items()
        if k != "historical_version_available"}) for p in h.annual))
    value = snapshot(store=FeatureArchive((archive(), archive("^NSEI")), fundamentals=(h,))).payload()
    assert value["fundamental_period_ids"] == []
    assert value["fundamental"]["status"] == "UNAVAILABLE"
    from app.fundamentals.fundamental_engine import analyze_fundamentals
    with pytest.raises(ValueError, match="latest analyses"):
        FeatureArchive((archive(),), fundamentals=(analyze_fundamentals(financials()),))


def test_current_sector_mapping_cannot_leak_backward():
    current = {"symbol": "TEST", "sector_id": "IT", "benchmark": "SECTOR", "source": "CURRENT_CONFIG",
        "version": "today", "observed_at": request().evaluation_times[0], "available_at": request().evaluation_times[0]}
    value = snapshot(store=FeatureArchive((archive(), archive("^NSEI"), archive("SECTOR")), sectors=(current,))).payload()
    assert value["sector_classification"]["sector_id"] == "UNKNOWN"
    assert not value["decision"]["channels"]["SECTOR_RS"]["available"]
    assert value["discovery"]["evidence"]["SECTOR_RS"]["status"] == "UNAVAILABLE"


def test_verified_historical_sector_admitted_only_with_causal_membership():
    at = request().evaluation_times[0]
    sector = {"symbol": "TEST", "sector_id": "IT", "benchmark": "SECTOR", "source": "ARCHIVE",
        "version": "v1", "observed_at": at - timedelta(days=1), "available_at": at - timedelta(days=1),
        "valid_from": at - timedelta(days=365), "valid_until": at + timedelta(days=365), "historical_verified": True}
    good = snapshot(store=FeatureArchive((archive(), archive("^NSEI"), archive("SECTOR")), sectors=(sector,))).payload()
    assert good["decision"]["channels"]["SECTOR_RS"]["available"]
    sector["available_at"] = at + timedelta(seconds=1)
    bad = snapshot(store=FeatureArchive((archive(), archive("^NSEI"), archive("SECTOR")), sectors=(sector,))).payload()
    assert not bad["decision"]["channels"]["SECTOR_RS"]["available"]


def test_historical_valuation_and_forecast_exclusions_preserved():
    value = snapshot(store=FeatureArchive((archive(), archive("^NSEI")), fundamentals=(financials(),))).payload()
    assert not value["valuation"]["decision_eligible"]
    assert value["forecast"]["short_term"]["calibration_status"] == "HEURISTIC_PRIOR"
    assert value["forecast"]["long_term"]["calibration_status"] == "UNAVAILABLE"
    assert value["forecast"]["short_term"]["evidence_audit"]["FUNDAMENTAL_QUALITY"]["available"] is False


def test_snapshot_is_deeply_immutable_and_rejects_outcomes():
    snap = snapshot()
    copy = snap.payload()
    copy["technical"]["technical_score"]["score"] = -100
    assert snap.payload()["technical"]["technical_score"]["score"] >= 0
    with pytest.raises(ValueError, match="Outcome/secret"):
        ReplaySnapshot.freeze({**copy, "forward_return": .5})
    with pytest.raises(ValueError, match="checksum"):
        ReplaySnapshot(snap.snapshot_id, canonical(copy))


def test_forward_prices_inaccessible_during_replay_and_labels_after_persistence(tmp_path, monkeypatch):
    from app.backtesting import runner
    seen = []
    actual_replay = runner.replay
    def guarded_replay(ctx):
        assert not hasattr(ctx, "future_prices") and not hasattr(ctx, "outcomes")
        assert "forward_return" not in canonical(ctx)
        return actual_replay(ctx)
    monkeypatch.setattr(runner, "replay", guarded_replay)
    class GuardedOutcomes(OutcomeStore):
        def load(self, symbol):
            persisted = list(RunStorage(tmp_path, "fixture").snapshots())
            assert len(persisted) == 2
            seen.append(symbol)
            return super().load(symbol)
    features = FeatureArchive((archive(), archive("OTHER"), archive("^NSEI")))
    outcomes = GuardedOutcomes((archive(), archive("OTHER"), archive("^NSEI")))
    run = run_backtest(request(("TEST", "OTHER")), features, outcomes, output_root=tmp_path,
        labels_as_of=utc(bars().available_at.iloc[-1]))
    assert run.snapshot_count == 2 and seen
    for s in RunStorage(tmp_path, "fixture").snapshots():
        assert "forward_return" not in s.payload_json


def test_label_side_changes_cannot_modify_predictions(tmp_path):
    req = request()
    features = FeatureArchive((archive(), archive("^NSEI")))
    a = run_backtest(req, features, OutcomeStore((archive(), archive("^NSEI"))), output_root=tmp_path / "a",
        labels_as_of=utc(bars().available_at.iloc[-1]))
    changed = bars()
    changed.loc[changed.index[66]:, ["Open", "High", "Low", "Close"]] *= 2
    b = run_backtest(req, features, OutcomeStore((archive(frame=changed), archive("^NSEI"))), output_root=tmp_path / "b",
        labels_as_of=utc(bars().available_at.iloc[-1]))
    assert list(RunStorage(tmp_path / "a", "fixture").snapshots()) == list(RunStorage(tmp_path / "b", "fixture").snapshots())
    assert a.metrics != b.metrics


def test_explicit_universe_normalized_and_survivorship_explicit():
    req = request((" tcs ", "TEST", "TCS"))
    symbols, meta = universe_at(req, req.evaluation_times[0])
    assert symbols == ("TCS", "TEST")
    assert meta["membership_as_of"] is None and meta["survivorship_status"] == "NOT_SURVIVORSHIP_FREE"


def test_current_universe_requires_explicit_opt_in():
    with pytest.raises(ValueError, match="opt-in"):
        request(universe_mode=UniverseMode.CURRENT_UNIVERSE_RESEARCH_ASSUMPTION)
    req = request(universe_mode=UniverseMode.CURRENT_UNIVERSE_RESEARCH_ASSUMPTION, allow_current_universe_assumption=True)
    assert universe_at(req, req.evaluation_times[0])[1]["survivorship_status"] == "NOT_SURVIVORSHIP_FREE"


@pytest.mark.parametrize("failure", ["MISSING", "CURRENT", "FUTURE", "EXPIRED"])
def test_verified_membership_fails_closed(failure):
    base = request(universe_mode=UniverseMode.VERIFIED_POINT_IN_TIME_UNIVERSE)
    at = base.evaluation_times[0]
    membership = MembershipSnapshot(("TEST",), at - timedelta(days=1), at - timedelta(days=1),
        at + timedelta(days=1), "ARCHIVE", "v1", True)
    if failure == "CURRENT":
        membership = replace(membership, historical_verified=False)
    if failure == "FUTURE":
        membership = replace(membership, available_at=at + timedelta(seconds=1))
    if failure == "EXPIRED":
        membership = replace(membership, valid_until=at)
    req = replace(base, membership=() if failure == "MISSING" else (membership,))
    with pytest.raises(ArchiveError, match="MEMBERSHIP"):
        universe_at(req, at)


def test_verified_membership_supported_without_using_current_provider():
    at = request().evaluation_times[0]
    m = MembershipSnapshot(("TEST",), at - timedelta(days=1), at - timedelta(days=1), at + timedelta(days=1), "ARCHIVE", "v1", True, True)
    req = request((), universe_mode=UniverseMode.VERIFIED_POINT_IN_TIME_UNIVERSE, membership=(m,))
    assert universe_at(req, at)[1]["survivorship_status"] == "VERIFIED_MEMBERSHIP_INCLUDING_DELISTED"


def window(day, end, maturity=None):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return EvaluationWindow(start + timedelta(days=day), start + timedelta(days=end), start + timedelta(days=maturity) if maturity is not None else None)


def test_chronological_split_and_walk_forward():
    a = TimeSplit(window(0, 10, 20), window(21, 30, 40), window(41, 50, 60))
    b = TimeSplit(window(0, 30, 40), window(41, 50, 60), window(61, 70, 80))
    folds = (WalkForwardFold(0, a, a.train.end), WalkForwardFold(1, b, b.train.end))
    assert validate_folds(folds) == folds
    with pytest.raises(ValueError, match="ordering"):
        validate_folds(tuple(reversed(folds)))


@pytest.mark.parametrize("train,validation", [(window(0, 20, 21), window(20, 30, 40)),
    (window(0, 10, 25), window(21, 30, 40)), (window(0, 10), window(21, 30, 40))])
def test_overlapping_prediction_or_label_windows_rejected(train, validation):
    with pytest.raises(ValueError):
        TimeSplit(train, validation, window(41, 50, 60))


def test_future_policy_freeze_rejected():
    split = TimeSplit(window(0, 10, 20), window(21, 30, 40), window(41, 50, 60))
    with pytest.raises(ValueError, match="frozen"):
        WalkForwardFold(0, split, split.validation.start)


def test_failure_isolated_per_symbol_date_and_manifest_complete(tmp_path):
    req = request(("MISSING", "TEST"))
    good = archive()
    run = run_backtest(req, FeatureArchive((good, archive("^NSEI"))), OutcomeStore((good, archive("^NSEI"))),
        output_root=tmp_path, labels_as_of=utc(bars().available_at.iloc[-1]))
    assert run.snapshot_count == 1 and run.failure_count == 1
    manifest = json.loads((Path(run.directory) / "manifest.json").read_text())
    assert manifest["configuration"]["code"]["git_commit"]
    assert manifest["configuration"]["code"]["app_source_hash"]
    assert manifest["model_engine_versions"]["forecast"][0] == "forecast-v1.0"
    assert manifest["point_in_time_assumptions"] and manifest["revision_history_status"]
    assert manifest["survivorship_status"] == ["NOT_SURVIVORSHIP_FREE"]
    assert run.metrics.payload()["failure_counts_by_phase"] == {"MARKET_DATA": 1}


def test_resume_is_idempotent_and_changed_configuration_rejected(tmp_path):
    features = FeatureArchive((archive(), archive("^NSEI")))
    outcomes = OutcomeStore((archive(), archive("^NSEI")))
    kwargs = dict(output_root=tmp_path, labels_as_of=utc(bars().available_at.iloc[-1]))
    a = run_backtest(request(), features, outcomes, **kwargs)
    b = run_backtest(request(), features, outcomes, resume=True, **kwargs)
    assert a == b
    assert len(list(RunStorage(tmp_path, "fixture").snapshots())) == 1
    with pytest.raises(ValueError, match="changed"):
        run_backtest(replace(request(), capital=200000), features, outcomes, resume=True, **kwargs)


def test_production_modules_byte_identical_to_forecast_v1_baseline():
    root = Path(__file__).resolve().parents[1]
    protected = ["app/technical_v2", "app/discovery", "app/forecasting", "app/valuation", "app/fundamentals",
        "app/analysis/decision_engine.py", "app/analysis/risk_engine.py", "app/analysis/market_scan_runner.py", "app/data"]
    paths = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", "d70338c", *protected], cwd=root).decode().splitlines()
    for path in paths:
        old = subprocess.check_output(["git", "show", "d70338c:" + path], cwd=root)
        assert (root / path).read_bytes().replace(b"\r\n", b"\n") == old.replace(b"\r\n", b"\n"), path


def test_calendar_verified_after_evaluation_rejected(monkeypatch):
    monkeypatch.setattr("app.technical_v2.bars.get_calendar", lambda e, y: {"verified_at": "2026-10-01T00:00:00+00:00"})
    with pytest.raises(ArchiveError, match="CALENDAR_NOT_VERIFIED_AS_OF"):
        context()


def test_calendar_change_after_preparation_rejected(monkeypatch):
    ctx = context()
    monkeypatch.setattr("app.technical_v2.bars.get_calendar", lambda e, y: {"verified_at": "2025-02-01T00:00:00+00:00"})
    result = replay(ctx)
    assert result.snapshot is None and result.failures[0].phase.value == "MARKET_DATA"


def test_cache_and_context_roundtrip_reproduce_identical_snapshot(tmp_path):
    storage = RunStorage(tmp_path, "fixture")
    storage.directory.mkdir(parents=True)
    item, ctx = archive(), context()
    archive_path = storage.cache_archive(item)
    assert load_bar_archive(archive_path) == item
    context_name = storage.write_context(ctx)
    restored = load_context(storage.directory / "contexts" / context_name)
    assert restored == ctx and replay(restored).snapshot == replay(ctx).snapshot
    assert storage.cache_archive(item) == archive_path


def test_extra_provider_payload_and_future_label_columns_never_enter_cache_or_model():
    frame = bars()
    frame["api_key"] = "SECRET_FIXTURE"
    frame["forward_return"] = .99
    item = archive(frame=frame)
    assert "SECRET_FIXTURE" not in item.rows_json and "forward_return" not in item.rows_json
    assert snapshot(store=FeatureArchive((item, archive("^NSEI")))) == snapshot()


def test_replay_never_calls_current_services_and_model_inputs_are_feature_only(monkeypatch):
    import importlib
    module = importlib.import_module("app.backtesting.replay")
    from app.backtesting.models import assert_feature_only
    def forbidden(*args, **kwargs):
        raise AssertionError("Current service called")
    monkeypatch.setattr("app.fundamentals.fundamental_service.FundamentalService.get", forbidden)
    monkeypatch.setattr("app.data.universe.service.UniverseService.load", forbidden, raising=False)
    decision, forecast = module.apply_decision_engine, module.apply_forecast
    observed = []
    def check_decision(record):
        assert_feature_only(record)
        observed.append("DECISION")
        return decision(record)
    def check_forecast(record, **kwargs):
        assert_feature_only(record)
        assert kwargs["mode"] == "HISTORICAL_REPLAY"
        observed.append("FORECAST")
        return forecast(record, **kwargs)
    monkeypatch.setattr(module, "apply_decision_engine", check_decision)
    monkeypatch.setattr(module, "apply_forecast", check_forecast)
    assert snapshot() and observed == ["DECISION", "FORECAST"]


def test_symbol_date_technical_failure_does_not_stop_later_event(tmp_path):
    req = request()
    early = utc(bars().available_at.iloc[2]) + timedelta(minutes=1)
    req = replace(req, evaluation_times=(early, *req.evaluation_times))
    store = FeatureArchive((archive(), archive("^NSEI")))
    result = run_backtest(req, store, OutcomeStore((archive(), archive("^NSEI"))), output_root=tmp_path,
        labels_as_of=utc(bars().available_at.iloc[-1]))
    assert result.snapshot_count == 1 and result.metrics.payload()["failure_counts_by_phase"] == {"TECHNICAL": 1}


def test_label_provider_failure_isolated_and_predictions_preserved(tmp_path):
    class BrokenLabelStore(OutcomeStore):
        def load(self, symbol):
            if symbol == "BAD":
                raise RuntimeError("sensitive raw provider details must not be serialized")
            return super().load(symbol)
    data = (archive(), archive("BAD"), archive("^NSEI"))
    run = run_backtest(request(("BAD", "TEST")), FeatureArchive(data), BrokenLabelStore(data),
        output_root=tmp_path, labels_as_of=utc(bars().available_at.iloc[-1]))
    assert run.snapshot_count == 2 and run.label_count == 6
    assert run.metrics.payload()["failure_counts_by_phase"] == {"LABEL": 1}
    assert "sensitive raw" not in (Path(run.directory) / "failures.jsonl").read_text()
    assert run.metrics.payload()["horizons"]["short_term"]["forecast"]["sample_count"] == 1


def test_missing_optional_benchmark_does_not_erase_technical_snapshot(tmp_path):
    run = run_backtest(request(), FeatureArchive((archive(),)), OutcomeStore((archive(),)), output_root=tmp_path,
        labels_as_of=utc(bars().available_at.iloc[-1]))
    assert run.snapshot_count == 1
    assert run.metrics.payload()["failure_counts_by_phase"] == {"MARKET_DATA": 1}
    snap, = RunStorage(tmp_path, "fixture").snapshots()
    assert not snap.payload()["decision"]["channels"]["MARKET_RS"]["available"]


def test_universe_failure_has_own_phase_and_no_market_access(tmp_path):
    req = request(universe_mode=UniverseMode.VERIFIED_POINT_IN_TIME_UNIVERSE)
    run = run_backtest(req, FeatureArchive(()), None, output_root=tmp_path, labels_as_of=req.evaluation_times[0])
    assert run.snapshot_count == 0 and run.metrics.payload()["failure_counts_by_phase"] == {"UNIVERSE": 1}


def test_forged_context_with_future_rows_rejected_before_models():
    ctx = context()
    ctx = replace(ctx, stock_json=archive().rows_json)
    result = replay(ctx)
    assert result.snapshot is None and result.failures[-1].phase.value == "MARKET_DATA"


def test_conflicting_fundamental_revision_isolated_from_technical():
    h = financials()
    duplicate = replace(h.annual[-1], revenue=999.)
    h = replace(h, annual=h.annual + (duplicate,))
    result = replay(context(store=FeatureArchive((archive(), archive("^NSEI")), fundamentals=(h,))))
    assert result.snapshot is not None
    assert result.failures[0].phase.value == "FUNDAMENTALS"
    assert result.snapshot.payload()["fundamental"]["status"] == "UNAVAILABLE"
