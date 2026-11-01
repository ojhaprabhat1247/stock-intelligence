"""Tests for app.evaluation.shadow_ledger and shadow_ledger_cli.

Verifies:
  1. Predictions frozen immutably into append-only ledger at time T.
  2. Predictions remain PENDING until maturity date; resolve only when archive data exists.
  3. Realized returns, excess returns, hit status, and failure tracking.
  4. Detection of repeated failure symbols.
  5. Calibration drift detection and governance revocation advisory.
  6. Idempotent recording and resolving.
  7. Full CLI workflow (record -> status -> resolve -> report).
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from app.backtesting.models import canonical
from app.evaluation.shadow_ledger import (
    ShadowOutcome,
    ShadowPerformanceReport,
    ShadowPredictionLedger,
    compute_maturity_session,
)
from app.evaluation.shadow_ledger_cli import main
from app.historical_data.market_archive import MarketArchive
from app.historical_data.models import HistoricalBarVersion, VerificationStatus
from app.historical_data.store import ArchiveStore


# ---------------------------------------------------------------------------
# Calendar Fixture
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr("app.data.calendar_service.is_trading_day", lambda d, e: d.weekday() < 5)


BASIS = {"verification_basis": "TEST_SHADOW_CAPTURE"}
NOW = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)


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


# ===========================================================================
# Test 1: Record Prediction Freezes Immutable Content
# ===========================================================================
def test_record_prediction_freezes_immutable_content(tmp_path):
    ledger = ShadowPredictionLedger(tmp_path / "ledger")

    pred = ledger.record_prediction(
        symbol="INFY",
        evaluation_time="2026-01-05T15:30:00+05:30",
        horizon="short_term",
        model_version="calibrated-platt-v1",
        probabilities={"upside_probability": 0.72, "neutral_probability": 0.18, "downside_probability": 0.10},
        confidence=85.0,
        anchor_price=1500.0,
        anchor_session="2026-01-05",
        regime="BULLISH",
        sector="Technology",
        experiment_id="exp-001",
    )

    assert pred.symbol == "INFY"
    assert pred.anchor_price == 1500.0
    assert pred.status == "PENDING_MATURITY"
    assert pred.expected_maturity_session == "2026-02-04"  # 20 trading days from Jan 5
    assert pred.signature != ""

    # Check persistence in JSONL
    preds = ledger.predictions()
    assert len(preds) == 1
    assert preds[0].prediction_id == pred.prediction_id


# ===========================================================================
# Test 2: Resolve Pending Matures Only When Session Reached
# ===========================================================================
def test_resolve_pending_matures_only_when_session_reached(tmp_path):
    ledger = ShadowPredictionLedger(tmp_path / "ledger")
    store = ArchiveStore(tmp_path / "archive")
    market = MarketArchive(store)

    # Ingest stock bars: anchor on Jan 5 (100.0) and maturity on Feb 4 (110.0 -> +10% UPSIDE)
    # Benchmark bars: Jan 5 (20000.0) and Feb 4 (20400.0 -> +2%)
    bars = [
        make_bar("INFY", "2026-01-05", 100.0),
        make_bar("INFY", "2026-02-04", 110.0),
        make_bar("^NSEI", "2026-01-05", 20000.0),
        make_bar("^NSEI", "2026-02-04", 20400.0),
    ]
    market.ingest(bars, source="ANGEL_ONE", now=NOW)

    # Record prediction with anchor on Jan 5
    pred = ledger.record_prediction(
        symbol="INFY",
        evaluation_time="2026-01-05T15:30:00+05:30",
        horizon="short_term",
        model_version="baseline",
        probabilities={"upside_probability": 0.80, "neutral_probability": 0.10, "downside_probability": 0.10},
        confidence=80.0,
        anchor_price=100.0,
        anchor_session="2026-01-05",
    )

    # 1. As of Jan 20: Horizon not mature yet
    resolved_early = ledger.resolve_pending(market, as_of_date="2026-01-20")
    assert len(resolved_early) == 0
    assert len(ledger.outcomes()) == 0

    # 2. As of Feb 4: Horizon mature!
    resolved = ledger.resolve_pending(market, as_of_date="2026-02-04")
    assert len(resolved) == 1
    out = resolved[0]

    assert out.symbol == "INFY"
    assert out.final_price == 110.0
    assert out.forward_return == pytest.approx(0.10)
    assert out.benchmark_return == pytest.approx(0.02)
    assert out.excess_return == pytest.approx(0.08)
    assert out.realized_class == "UPSIDE"
    assert out.hit is True
    assert out.is_failure is False
    assert out.resolution_status == "RESOLVED_SUCCESS"


# ===========================================================================
# Test 3: Repeated Failure Detection
# ===========================================================================
def test_repeated_failure_detection(tmp_path):
    """Symbol that fails multiple times must be surfaced in repeated_failures."""
    ledger = ShadowPredictionLedger(tmp_path / "ledger")
    store = ArchiveStore(tmp_path / "archive")
    market = MarketArchive(store)

    # Ingest bars for a losing stock (dropped -15% in period 1, -10% in period 2)
    bars = [
        make_bar("LOSER", "2026-01-05", 100.0),
        make_bar("LOSER", "2026-02-04", 85.0),
        make_bar("LOSER", "2026-02-05", 85.0),
        make_bar("LOSER", "2026-03-09", 76.5),
    ]
    market.ingest(bars, source="ANGEL_ONE", now=NOW)

    # Prediction 1: High bullish upside (0.75), but realized DOWNSIDE (-15%) -> Failure 1
    ledger.record_prediction(
        symbol="LOSER",
        evaluation_time="2026-01-05T15:30:00+05:30",
        horizon="short_term",
        model_version="candidate",
        probabilities={"upside_probability": 0.75, "neutral_probability": 0.15, "downside_probability": 0.10},
        confidence=80.0,
        anchor_price=100.0,
        anchor_session="2026-01-05",
    )
    # Prediction 2: High bullish upside (0.70), but realized DOWNSIDE (-10%) -> Failure 2
    ledger.record_prediction(
        symbol="LOSER",
        evaluation_time="2026-02-05T15:30:00+05:30",
        horizon="short_term",
        model_version="candidate",
        probabilities={"upside_probability": 0.70, "neutral_probability": 0.15, "downside_probability": 0.15},
        confidence=80.0,
        anchor_price=85.0,
        anchor_session="2026-02-05",
    )

    ledger.resolve_pending(market, as_of_date="2026-03-10")
    rep = ledger.evaluate_performance()

    assert rep.failed_predictions_count == 2
    assert len(rep.repeated_failures) == 1
    rf = rep.repeated_failures[0]
    assert rf["symbol"] == "LOSER"
    assert rf["failure_count"] == 2
    assert rf["total_evaluations"] == 2


# ===========================================================================
# Test 4: Calibration Drift Detection
# ===========================================================================
def test_calibration_drift_detection(tmp_path):
    """Widening gap between predicted probability and win rate triggers drift alert."""
    ledger = ShadowPredictionLedger(tmp_path / "ledger")
    outs = []
    now_iso = "2026-05-01T00:00:00+00:00"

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

    for i in range(20):
        actual = "UPSIDE" if i < 2 else "DOWNSIDE"  # Only 10% win rate!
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

    rep = ledger.evaluate_performance(drift_window_size=20)
    assert rep.calibration_drift_detected is True
    assert "ADVISE_GOVERNANCE_REVOCATION" in rep.governance_recommendation


# ===========================================================================
# Test 5: Idempotency
# ===========================================================================
def test_idempotency(tmp_path):
    ledger = ShadowPredictionLedger(tmp_path / "ledger")
    store = ArchiveStore(tmp_path / "archive")
    market = MarketArchive(store)

    market.ingest([make_bar("TEST", "2026-01-05", 50.0), make_bar("TEST", "2026-02-04", 55.0)], source="ANGEL_ONE", now=NOW)

    kwargs = dict(
        symbol="TEST",
        evaluation_time="2026-01-05T15:30:00+05:30",
        horizon="short_term",
        model_version="base",
        probabilities={"upside_probability": 0.6, "neutral_probability": 0.2, "downside_probability": 0.2},
        confidence=70.0,
        anchor_price=50.0,
        anchor_session="2026-01-05",
    )

    # Record twice
    p1 = ledger.record_prediction(**kwargs)
    p2 = ledger.record_prediction(**kwargs)
    assert p1.prediction_id == p2.prediction_id
    assert len(ledger.predictions()) == 1

    # Resolve twice
    r1 = ledger.resolve_pending(market, as_of_date="2026-02-10")
    r2 = ledger.resolve_pending(market, as_of_date="2026-02-10")
    assert len(r1) == 1
    assert len(r2) == 0  # Already resolved
    assert len(ledger.outcomes()) == 1


# ===========================================================================
# Test 6: Full CLI Workflow (record -> status -> resolve -> report)
# ===========================================================================
def test_cli_workflow_end_to_end(tmp_path, capsys):
    ledger_dir = tmp_path / "ledger"
    archive_dir = tmp_path / "archive"
    store = ArchiveStore(archive_dir)
    market = MarketArchive(store)

    market.ingest([make_bar("CLI_STOCK", "2026-01-05", 200.0), make_bar("CLI_STOCK", "2026-02-04", 215.0)], source="ANGEL_ONE", now=NOW)

    preds_file = tmp_path / "preds.json"
    preds_file.write_text(canonical([
        {
            "symbol": "CLI_STOCK",
            "evaluation_time": "2026-01-05T15:30:00+05:30",
            "horizon": "short_term",
            "model_version": "candidate-platt",
            "probabilities": {"upside_probability": 0.70, "neutral_probability": 0.15, "downside_probability": 0.15},
            "confidence": 75.0,
            "anchor_price": 200.0,
            "anchor_session": "2026-01-05",
        }
    ]))

    # 1. Record
    rc_rec = main([
        "record",
        "--predictions-file", str(preds_file),
        "--ledger-dir", str(ledger_dir),
        "--recorded-at", "2026-01-05T16:00:00+00:00",
    ])
    assert rc_rec == 0

    # 2. Status
    rc_stat = main(["status", "--ledger-dir", str(ledger_dir)])
    assert rc_stat == 0
    st = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert st["total_predictions"] == 1
    assert st["pending_maturity_count"] == 1

    # 3. Resolve
    rc_res = main([
        "resolve",
        "--ledger-dir", str(ledger_dir),
        "--archive-root", str(archive_dir),
        "--as-of-date", "2026-02-04",
    ])
    assert rc_res == 0

    # 4. Report
    report_file = tmp_path / "shadow_report.json"
    rc_rep = main([
        "report",
        "--ledger-dir", str(ledger_dir),
        "--output", str(report_file),
    ])
    assert rc_rep == 0
    assert report_file.exists()

    rep_doc = json.loads(report_file.read_text())
    assert rep_doc["schema"] == "stock-intelligence-shadow-performance-v1.0"
    assert rep_doc["resolved_count"] == 1
    assert rep_doc["hit_count"] == 1
    assert rep_doc["governance_recommendation"] == "CONTINUE_PAPER_TESTING"
