"""Tests for the end-to-end production pipeline integration with Alpha Ensemble and Portfolio Optimizer."""
from datetime import datetime, date, timezone
import json
from pathlib import Path
import pytest
import urllib.request

from app.cli import run_master_cli
from app.daily_pipeline.cli import run_daily_pipeline_cli
from app.daily_pipeline.orchestrator import DailyPipelineConfig, DailyPipelineOrchestrator
from app.dashboard.server import ControlCenterServer
from app.ensemble.models import MarketRegime
from app.historical_data.market_archive import MarketArchive
from app.historical_data.models import HistoricalBarVersion, VerificationStatus
from app.historical_data.store import ArchiveStore
from app.supervisor.engine import AutonomousSupervisor
from app.supervisor.state import SupervisorPhase


@pytest.fixture(autouse=True)
def calendar_mock(monkeypatch):
    """NSE trading days Monday-Friday in tests."""
    monkeypatch.setattr("app.data.calendar_service.is_trading_day", lambda d, e: d.weekday() < 5)


def _make_bar(symbol: str, session: date, close: float, volume: float = 100_000.0) -> HistoricalBarVersion:
    day = str(session)
    avail = f"{day}T10:01:00+00:00"
    return HistoricalBarVersion(
        symbol=symbol,
        exchange="NSE",
        source="ANGEL_ONE",
        interval="1d",
        event_time=day,
        open=close * 0.995,
        high=close * 1.015,
        low=close * 0.985,
        close=close,
        volume=volume,
        version=f"cap:ANGEL_ONE:{day}:r1",
        verification_status=VerificationStatus.VERIFIED_POINT_IN_TIME,
        observed_at=avail,
        available_at=avail,
        price_basis="ANGEL_ONE_DAILY_AS_PUBLISHED",
        comparable_prices_verified=True,
        provenance_json={"verification_basis": "TEST_PIPELINE"},
    )


@pytest.fixture
def synthetic_archive(tmp_path) -> Path:
    archive_dir = tmp_path / "archive"
    store = ArchiveStore(archive_dir)
    market = MarketArchive(store)

    sessions = [
        date(2026, 10, 12),
        date(2026, 10, 13),
        date(2026, 10, 14),
        date(2026, 10, 15),
        date(2026, 10, 16),
        date(2026, 10, 19),
        date(2026, 10, 20),
        date(2026, 10, 21),
        date(2026, 10, 22),
        date(2026, 10, 23),
        date(2026, 10, 26),
        date(2026, 10, 27),
        date(2026, 10, 28),
    ]

    bars = []
    for i, s in enumerate(sessions):
        infy_c = 1500.0 * (1.0 + 0.005 * i)
        rel_c = 2500.0 * (1.0 + 0.008 * i)
        tcs_c = 3500.0 * (1.0 + 0.004 * i)
        nsei_c = 24000.0 * (1.0 + 0.006 * i)
        bars.append(_make_bar("INFY", s, infy_c))
        bars.append(_make_bar("RELIANCE", s, rel_c))
        bars.append(_make_bar("TCS", s, tcs_c))
        bars.append(_make_bar("^NSEI", s, nsei_c))

    market.ingest(bars, source="ANGEL_ONE", now=datetime(2026, 10, 28, 16, 0, tzinfo=timezone.utc))
    return archive_dir


def test_pipeline_with_alpha_ensemble_and_regime_detection(synthetic_archive):
    config = DailyPipelineConfig(
        archive_root=synthetic_archive,
        symbols=["INFY", "RELIANCE", "TCS"],
        benchmark_symbol="^NSEI",
        as_of=datetime(2026, 10, 28, 16, 0, tzinfo=timezone.utc),
        auto_backfill=False,
        use_ensemble=True,
        use_optimizer=False,
    )
    orchestrator = DailyPipelineOrchestrator(config)
    result = orchestrator.run()

    assert result.status == "SUCCESS"
    assert result.digest.market_regime is not None
    assert result.digest.market_regime in [r.value for r in MarketRegime]
    assert len(result.digest.factor_attributions) == 3
    for sym in ["INFY", "RELIANCE", "TCS"]:
        assert sym in result.digest.factor_attributions
        attr = result.digest.factor_attributions[sym]
        assert "TECHNICAL_MOMENTUM" in attr
        assert "MULTI_HORIZON_FORECAST" in attr


def test_pipeline_with_portfolio_optimizer_allocation(synthetic_archive):
    config = DailyPipelineConfig(
        archive_root=synthetic_archive,
        symbols=["INFY", "RELIANCE", "TCS"],
        benchmark_symbol="^NSEI",
        as_of=datetime(2026, 10, 28, 16, 0, tzinfo=timezone.utc),
        auto_backfill=False,
        use_ensemble=True,
        use_optimizer=True,
        optimization_method="MAX_SHARPE",
    )
    orchestrator = DailyPipelineOrchestrator(config)
    result = orchestrator.run()

    assert result.status == "SUCCESS"
    if result.digest.optimization_weights:
        weights = result.digest.optimization_weights
        total_w = sum(weights.values())
        assert total_w <= 1.0 + 1e-4
        assert result.digest.risk_contributions is not None
        assert len(result.staged_orders) > 0


def test_pipeline_briefing_markdown_and_ascii_formatting(synthetic_archive):
    config = DailyPipelineConfig(
        archive_root=synthetic_archive,
        symbols=["INFY", "RELIANCE", "TCS"],
        benchmark_symbol="^NSEI",
        as_of=datetime(2026, 10, 28, 16, 0, tzinfo=timezone.utc),
        auto_backfill=False,
        use_ensemble=True,
        use_optimizer=True,
        optimization_method="RISK_PARITY",
    )
    orchestrator = DailyPipelineOrchestrator(config)
    result = orchestrator.run()

    md = result.digest.to_markdown()
    assert "# Daily Executive Intelligence Briefing" in md
    assert "Market Regime" in md

    ascii_out = result.digest.to_ascii()
    assert "DAILY EXECUTIVE INTELLIGENCE BRIEFING" in ascii_out
    assert "Market Regime" in ascii_out


def test_supervisor_regime_conditioned_sentinel_risk_ratchet(tmp_path):
    supervisor = AutonomousSupervisor(archive_root=tmp_path, dry_run=True)

    # 1. High Volatility regime scales trailing stop to 5%
    supervisor.state.market_regime = "HIGH_VOLATILITY"
    now_utc = datetime(2026, 10, 28, 5, 0, tzinfo=timezone.utc)  # 10:30 IST
    ev_vol = supervisor.step(now=now_utc)
    assert ev_vol.phase == SupervisorPhase.INTRADAY_SURVEILLANCE
    assert supervisor.sentinel.trailing_stop_pct == 0.05

    # 2. Bear Trending regime tightens defensive trailing stop to 2.5%
    supervisor.state.market_regime = "BEAR_TRENDING"
    ev_bear = supervisor.step(now=now_utc)
    assert ev_bear.phase == SupervisorPhase.INTRADAY_SURVEILLANCE
    assert supervisor.sentinel.trailing_stop_pct == 0.025

    # 3. Bull Trending regime sets standard 3% stop
    supervisor.state.market_regime = "BULL_TRENDING"
    ev_bull = supervisor.step(now=now_utc)
    assert ev_bull.phase == SupervisorPhase.INTRADAY_SURVEILLANCE
    assert supervisor.sentinel.trailing_stop_pct == 0.03


def test_master_cli_pipeline_subcommand_with_ensemble_and_optimizer(synthetic_archive, capsys):
    code = run_master_cli([
        "pipeline",
        "--archive", str(synthetic_archive),
        "--symbols", "INFY,RELIANCE",
        "--dry-run",
        "--optimizer-method", "RISK_PARITY",
        "--print-markdown",
    ])
    assert code == 0
    captured = capsys.readouterr().out
    assert "Daily Executive Intelligence Briefing" in captured


def test_dashboard_server_pipeline_run_rest_endpoint(synthetic_archive):
    server = ControlCenterServer(host="127.0.0.1", port=8945, archive_root=synthetic_archive)
    server.start()
    try:
        url = "http://127.0.0.1:8945/api/pipeline/run"
        payload = json.dumps({
            "symbols": ["INFY", "RELIANCE"],
            "use_ensemble": True,
            "use_optimizer": True,
            "optimization_method": "MAX_SHARPE",
            "dry_run": True,
        }).encode("utf-8")

        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert data["status"] == "SUCCESS"
            assert "market_regime" in data
            assert "staged_orders_count" in data
    finally:
        server.stop()
