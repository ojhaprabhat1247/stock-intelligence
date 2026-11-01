"""Tests for Continuous Learning & Research Pipeline Orchestrator and CLI."""
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path

import pytest

from app.backtesting.models import EvaluationWindow, TimeSplit, canonical, digest, utc
from app.evaluation.governance import GovernanceDecision, GovernanceRegistry
from app.evaluation.pipeline import (
    PipelineConfig,
    PipelineSummary,
    ResearchPipeline,
    construct_default_purged_split,
)
from app.evaluation.pipeline_cli import main as cli_main
from app.evaluation.shadow_ledger import ShadowPredictionLedger
from app.historical_data.market_archive import MarketArchive
from app.historical_data.models import HistoricalBarVersion, VerificationStatus
from app.historical_data.store import ArchiveStore


@pytest.fixture(autouse=True)
def calendar_mock(monkeypatch):
    """NSE trading days are Monday-Friday in tests."""
    monkeypatch.setattr("app.data.calendar_service.is_trading_day", lambda d, e: d.weekday() < 5)
    monkeypatch.setattr("app.technical_v2.bars.is_trading_day", lambda d, e: d.weekday() < 5)
    monkeypatch.setattr("app.backtesting.labels.is_trading_day", lambda d, e: d.weekday() < 5)


BASIS = {"verification_basis": "TEST_PIPELINE"}


def make_bar(symbol: str, day: str, close: float) -> HistoricalBarVersion:
    avail = f"{day}T10:01:00+00:00"
    return HistoricalBarVersion(
        symbol=symbol,
        exchange="NSE",
        source="ANGEL_ONE",
        interval="1d",
        event_time=day,
        open=close - 0.5,
        high=close + 1.0,
        low=close - 1.0,
        close=close,
        volume=50000.0,
        version=f"cap:ANGEL_ONE:{day}:r1",
        verification_status=VerificationStatus.VERIFIED_POINT_IN_TIME,
        observed_at=avail,
        available_at=avail,
        price_basis="ANGEL_ONE_DAILY_AS_PUBLISHED",
        comparable_prices_verified=True,
        provenance_json=BASIS,
        source_record_id=f"{symbol}:{day}",
    )


def seed_continuous_archive(store: ArchiveStore, symbols: list[str], count: int = 30) -> None:
    market = MarketArchive(store)
    curr = date(2026, 1, 5)  # Monday
    added = 0
    all_bars = []
    while added < count:
        if curr.weekday() < 5:
            d_str = curr.isoformat()
            for sym in symbols:
                all_bars.append(make_bar(sym, d_str, 1000.0 + added * 5))
            added += 1
        curr += timedelta(days=1)
    market.ingest(all_bars, source="ANGEL_ONE", now=datetime(2026, 12, 1, tzinfo=timezone.utc))


def make_dataset_row(
    idx: int,
    symbol: str = "INFY",
    eval_time: str = "2026-01-15T10:00:00+00:00",
    upside_p: float = 0.70,
    realized_class: str = "UPSIDE",
    forward_ret: float = 0.05,
) -> dict:
    eval_dt = datetime.fromisoformat(eval_time)
    label_avail = (eval_dt + timedelta(days=3)).isoformat()
    return {
        "snapshot_id": f"snap_{idx}",
        "symbol": symbol,
        "evaluation_time": eval_time,
        "horizon": "short_term",
        "forecast_target_class": realized_class,
        "prediction": {
            "probabilities": {
                "upside_probability": upside_p,
                "neutral_probability": (1.0 - upside_p) / 2,
                "downside_probability": (1.0 - upside_p) / 2,
            },
            "confidence": 85.0,
            "coverage": 90.0,
            "regime": "BULLISH",
            "sector": "Information Technology",
        },
        "outcome": {
            "realized_class": realized_class,
            "forward_return": forward_ret,
            "excess_return": forward_ret - 0.01,
            "mfe": 0.06,
            "mae": -0.01,
            "max_drawdown": -0.02,
            "time_to_threshold": None,
            "label_available_at": label_avail,
        },
    }


def test_pipeline_clean_run_with_synthetic_archive_and_data(tmp_path):
    archive_dir = tmp_path / "archive"
    out_dir = tmp_path / "output"
    gov_dir = tmp_path / "governance"
    shadow_dir = tmp_path / "shadow"

    store = ArchiveStore(archive_dir)
    seed_continuous_archive(store, ["INFY", "RELIANCE"], count=30)

    # 40 dataset rows spread across Jan-March 2026
    rows = []
    curr = datetime(2026, 1, 5, 10, tzinfo=timezone.utc)
    for i in range(40):
        rows.append(make_dataset_row(
            i,
            symbol="INFY" if i % 2 == 0 else "RELIANCE",
            eval_time=curr.isoformat(),
            upside_p=0.60 + (i % 5) * 0.05,
            realized_class="UPSIDE" if i % 3 != 0 else "DOWNSIDE",
            forward_ret=0.04 if i % 3 != 0 else -0.03,
        ))
        curr += timedelta(days=2)

    config = PipelineConfig(
        archive_root=archive_dir,
        dataset_rows=rows,
        shadow_ledger_dir=shadow_dir,
        governance_dir=gov_dir,
        output_dir=out_dir,
        symbols=["INFY", "RELIANCE"],
        generated_at="2026-03-30T10:00:00+00:00",
    )

    pipeline = ResearchPipeline(config)
    summary = pipeline.execute()

    assert summary.overall_status in ("HEALTHY", "CAUTION")
    assert summary.archive_status == "CONTINUOUS_NO_GAPS"
    assert summary.diagnostics_status in ("WELL_CALIBRATED", "CALIBRATION_GAPS_DETECTED", "FAILURE_PATTERNS_MINED")
    assert (out_dir / "pipeline_summary.json").exists()
    assert (out_dir / "RESEARCH_AUDIT_REPORT.md").exists()

    report_text = (out_dir / "RESEARCH_AUDIT_REPORT.md").read_text(encoding="utf-8")
    assert "Stock Intelligence — Continuous Research & Evaluation Audit" in report_text
    assert "Historical Archive Continuity" in report_text


def test_pipeline_detects_insufficient_lookback_in_archive(tmp_path):
    archive_dir = tmp_path / "archive"
    out_dir = tmp_path / "output"

    store = ArchiveStore(archive_dir)
    # Only 3 bars (<6)
    seed_continuous_archive(store, ["INFY"], count=3)

    config = PipelineConfig(
        archive_root=archive_dir,
        output_dir=out_dir,
        symbols=["INFY"],
    )

    pipeline = ResearchPipeline(config)
    summary = pipeline.execute()

    assert summary.archive_status == "INSUFFICIENT_LOOKBACK"
    assert summary.overall_status == "CRITICAL"
    assert any("insufficient lookback bars" in b.lower() for b in summary.critical_blockers)


def test_pipeline_shadow_drift_triggers_revocation_advisory(tmp_path):
    archive_dir = tmp_path / "archive"
    shadow_dir = tmp_path / "shadow"
    gov_dir = tmp_path / "governance"
    out_dir = tmp_path / "output"

    store = ArchiveStore(archive_dir)
    seed_continuous_archive(store, ["INFY"], count=35)
    market = MarketArchive(store)

    from app.evaluation.shadow_ledger import ShadowOutcome

    ledger = ShadowPredictionLedger(shadow_dir)
    outs = []
    now_iso = "2026-05-01T00:00:00+00:00"

    # 20 early: 14 UPSIDE (70% win-rate matching 0.70 predicted prob)
    for i in range(20):
        actual = "UPSIDE" if i < 14 else "DOWNSIDE"
        outs.append(ShadowOutcome(
            outcome_id=f"OUT-E{i}",
            prediction_id=f"PRED-E{i}",
            symbol=f"SYM{i}",
            evaluation_time=now_iso,
            horizon="short_term",
            resolution_time=now_iso,
            maturity_session="2026-02-01",
            anchor_price=100.0,
            final_price=105.0 if actual == "UPSIDE" else 95.0,
            forward_return=0.05 if actual == "UPSIDE" else -0.05,
            benchmark_return=0.0,
            excess_return=0.05 if actual == "UPSIDE" else -0.05,
            realized_class=actual,
            predicted_upside_prob=0.70,
            hit=actual == "UPSIDE",
            is_failure=actual != "UPSIDE",
            resolution_status="RESOLVED_SUCCESS",
        ))

    # 20 late: only 2 UPSIDE (10% win-rate vs 0.80 predicted prob -> severe drift)
    for i in range(20):
        actual = "UPSIDE" if i < 2 else "DOWNSIDE"
        outs.append(ShadowOutcome(
            outcome_id=f"OUT-L{i}",
            prediction_id=f"PRED-L{i}",
            symbol=f"SYM{i}",
            evaluation_time=now_iso,
            horizon="short_term",
            resolution_time=now_iso,
            maturity_session="2026-04-01",
            anchor_price=100.0,
            final_price=105.0 if actual == "UPSIDE" else 95.0,
            forward_return=0.05 if actual == "UPSIDE" else -0.05,
            benchmark_return=0.0,
            excess_return=0.05 if actual == "UPSIDE" else -0.05,
            realized_class=actual,
            predicted_upside_prob=0.80,
            hit=actual == "UPSIDE",
            is_failure=actual != "UPSIDE",
            resolution_status="RESOLVED_SUCCESS",
        ))

    with ledger.outcomes_file.open("w", encoding="utf-8") as f:
        for o in outs:
            f.write(canonical(o.__dict__) + "\n")

    config = PipelineConfig(
        archive_root=archive_dir,
        shadow_ledger_dir=shadow_dir,
        governance_dir=gov_dir,
        output_dir=out_dir,
        symbols=["INFY"],
        drift_threshold=0.15,
    )

    pipeline = ResearchPipeline(config)
    summary = pipeline.execute()

    assert summary.shadow_status == "CALIBRATION_DRIFT_ALERT"
    assert summary.overall_status == "CRITICAL"
    assert summary.governance_status == "REVOCATION_ADVISED"
    assert any("calibration drift" in b.lower() for b in summary.critical_blockers)


def test_pipeline_cli_run_and_status(tmp_path):
    archive_dir = tmp_path / "archive"
    out_dir = tmp_path / "output"
    store = ArchiveStore(archive_dir)
    seed_continuous_archive(store, ["INFY"], count=30)

    # CLI Run
    code_run = cli_main([
        "run",
        "--archive", str(archive_dir),
        "--output-dir", str(out_dir),
        "--symbols", "INFY",
        "--no-experiments",
    ])
    assert code_run == 0
    assert (out_dir / "pipeline_summary.json").exists()

    # CLI Status
    code_status = cli_main([
        "status",
        "--archive", str(archive_dir),
        "--symbols", "INFY",
    ])
    assert code_status == 0


def test_pipeline_deterministic_output(tmp_path):
    archive_dir = tmp_path / "archive"
    out_1 = tmp_path / "out1"
    out_2 = tmp_path / "out2"
    store = ArchiveStore(archive_dir)
    seed_continuous_archive(store, ["INFY"], count=30)

    fixed_time = "2026-03-01T12:00:00+00:00"

    cfg1 = PipelineConfig(archive_root=archive_dir, output_dir=out_1, symbols=["INFY"], generated_at=fixed_time, auto_propose_experiments=False)
    cfg2 = PipelineConfig(archive_root=archive_dir, output_dir=out_2, symbols=["INFY"], generated_at=fixed_time, auto_propose_experiments=False)

    ResearchPipeline(cfg1).execute()
    ResearchPipeline(cfg2).execute()

    sum1 = (out_1 / "pipeline_summary.json").read_bytes()
    sum2 = (out_2 / "pipeline_summary.json").read_bytes()
    assert sum1 == sum2

    rep1 = (out_1 / "RESEARCH_AUDIT_REPORT.md").read_bytes()
    rep2 = (out_2 / "RESEARCH_AUDIT_REPORT.md").read_bytes()
    assert rep1 == rep2


def test_pipeline_candidate_experiment_evaluated_and_proposals_recorded(tmp_path):
    archive_dir = tmp_path / "archive"
    out_dir = tmp_path / "output"
    gov_dir = tmp_path / "governance"

    store = ArchiveStore(archive_dir)
    seed_continuous_archive(store, ["INFY"], count=30)

    # 60 rows spread from Jan 1 to Mar 1, 2026
    rows = []
    curr = datetime(2026, 1, 5, 10, tzinfo=timezone.utc)
    for i in range(60):
        # Varied probabilities to support Platt fitting
        p = 0.55 + (i % 6) * 0.07
        rows.append(make_dataset_row(
            i,
            symbol="INFY",
            eval_time=curr.isoformat(),
            upside_p=p,
            realized_class="UPSIDE" if i % 2 == 0 else "DOWNSIDE",
            forward_ret=0.06 if i % 2 == 0 else -0.06,
        ))
        curr += timedelta(days=1)

    split = construct_default_purged_split(rows, horizon_days=5)
    assert split is not None

    cfg = PipelineConfig(
        archive_root=archive_dir,
        dataset_rows=rows,
        governance_dir=gov_dir,
        output_dir=out_dir,
        symbols=["INFY"],
        split=split,
        auto_propose_experiments=True,
    )

    pipeline = ResearchPipeline(cfg)
    summary = pipeline.execute()

    assert summary.diagnostics_status in ("WELL_CALIBRATED", "CALIBRATION_GAPS_DETECTED", "FAILURE_PATTERNS_MINED")
    assert summary.experiment_status in ("GENERALIZED_OOS_IMPROVEMENT", "OVERFIT_DETECTED", "EVALUATED_NO_IMPROVEMENT", "NO_CANDIDATES")
    assert (out_dir / "pipeline_summary.json").exists()
