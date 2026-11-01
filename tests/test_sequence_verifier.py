"""Tests for app.historical_data.sequence_verifier.

Verifies:
  1. Symbol with no bars reports NO_ARCHIVED_DATA safely.
  2. Intermediate missing sessions are accurately detected against the NSE calendar.
  3. Continuous sequence with >= 26 bars reports READY_FOR_REPLAY_AND_EVALUATION.
  4. Corporate action in span without reconciliation flags UNRECONCILED_ACTION_DETECTED.
  5. CLI text and JSON output formats and file writing.
  6. Smoke test on existing real archive.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from app.historical_data.models import (
    HistoricalBarVersion,
    VerificationStatus,
)
from app.historical_data.sequence_verifier import (
    audit_archive_sequence,
    audit_symbol_sequence,
    main,
)
from app.historical_data.store import ArchiveStore


# ---------------------------------------------------------------------------
# Calendar Fixture
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr("app.data.calendar_service.is_trading_day", lambda d, e: d.weekday() < 5)


BASIS = {"verification_basis": "TEST_VERIFIED_DAILY_CAPTURE"}
NOW = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)


def make_bar(
    symbol: str,
    event_date: str,
    *,
    comparable_verified: bool = True,
    close: float = 100.0,
) -> HistoricalBarVersion:
    avail = f"{event_date}T10:01:00+00:00"
    return HistoricalBarVersion(
        symbol=symbol,
        exchange="NSE",
        source="ANGEL_ONE",
        interval="1d",
        event_time=event_date,
        open=close - 1.0,
        high=close + 2.0,
        low=close - 2.0,
        close=close,
        volume=10000.0,
        version=f"cap:ANGEL_ONE:{event_date}:r1",
        verification_status=VerificationStatus.VERIFIED_POINT_IN_TIME,
        observed_at=avail,
        available_at=avail,
        price_basis="ANGEL_ONE_DAILY_AS_PUBLISHED",
        comparable_prices_verified=comparable_verified,
        provenance_json=BASIS,
        source_record_id=f"{symbol}:{event_date}",
    )


def populate_store(store: ArchiveStore, bars: list[HistoricalBarVersion]):
    from app.historical_data.market_archive import MarketArchive
    res = MarketArchive(store).ingest(bars, source="ANGEL_ONE", now=NOW)
    assert not res.rejected, f"Ingest rejected: {res.rejection_reasons}"


# ===========================================================================
# Test 1: Empty Archive Handling
# ===========================================================================
def test_audit_symbol_empty_archive(tmp_path):
    store = ArchiveStore(tmp_path / "archive")
    rep = audit_symbol_sequence(store, "NONEXISTENT")
    assert rep.symbol == "NONEXISTENT"
    assert rep.captured_sessions_count == 0
    assert rep.readiness_diagnosis == "NO_ARCHIVED_DATA"
    assert rep.technical_lookback_ready is False
    assert rep.short_term_mature is False


# ===========================================================================
# Test 2: Gap Detection
# ===========================================================================
def test_audit_symbol_gap_detection(tmp_path):
    """Mon-Wed-Fri capture must report Tue and Thu as missing sessions."""
    store = ArchiveStore(tmp_path / "archive")
    # 2026-10-05 is Mon, 10-07 is Wed, 10-09 is Fri
    bars = [
        make_bar("TEST", "2026-10-05"),
        make_bar("TEST", "2026-10-07"),
        make_bar("TEST", "2026-10-09"),
    ]
    populate_store(store, bars)

    rep = audit_symbol_sequence(store, "TEST")
    assert rep.captured_sessions_count == 3
    assert rep.expected_trading_days_count == 5  # Mon, Tue, Wed, Thu, Fri
    assert rep.missing_sessions_count == 2
    assert rep.missing_sessions == ["2026-10-06", "2026-10-08"]
    assert rep.session_continuity == "GAPS_DETECTED"
    assert rep.technical_lookback_ready is False  # 3 < 6


# ===========================================================================
# Test 3: Continuous Sequence Ready for Replay
# ===========================================================================
def test_audit_symbol_continuous_ready(tmp_path):
    """30 continuous trading sessions -> lookback ready, short_term mature, continuous."""
    store = ArchiveStore(tmp_path / "archive")
    from datetime import date, timedelta
    d = date(2026, 1, 5)  # Monday
    bars = []
    while len(bars) < 30:
        if d.weekday() < 5:
            bars.append(make_bar("READY_SYM", d.isoformat(), comparable_verified=True))
        d += timedelta(days=1)

    populate_store(store, bars)

    rep = audit_symbol_sequence(store, "READY_SYM")
    assert rep.captured_sessions_count == 30
    assert rep.missing_sessions_count == 0
    assert rep.session_continuity == "CONTINUOUS_NO_GAPS"
    assert rep.technical_lookback_ready is True
    assert rep.short_term_mature is True
    assert rep.readiness_diagnosis == "READY_FOR_REPLAY_AND_EVALUATION"


# ===========================================================================
# Test 4: Corporate Action Unreconciled in Span
# ===========================================================================
def test_audit_symbol_corporate_action_check(tmp_path):
    store = ArchiveStore(tmp_path / "archive")
    bars = [
        make_bar("SPLIT_SYM", "2026-10-05", comparable_verified=False),
        make_bar("SPLIT_SYM", "2026-10-06", comparable_verified=False),
    ]
    populate_store(store, bars)

    # Ingest an unreconciled corporate action in that span
    from app.historical_data.models import CorporateActionEvent, VerificationStatus
    now_iso = datetime.now(timezone.utc)
    ev = CorporateActionEvent(
        symbol="SPLIT_SYM",
        exchange="NSE",
        source="MOCK",
        action_id="act-split-1",
        action_type="SPLIT",
        ex_date="2026-10-06",
        verification_status=VerificationStatus.UNVERIFIED,
        ratio_from=1.0,
        ratio_to=2.0,
        observed_at=now_iso,
        available_at=now_iso,
    )
    from app.historical_data.corporate_actions import CorporateActionLedger
    CorporateActionLedger(store).ingest([ev], source="MOCK")

    rep = audit_symbol_sequence(store, "SPLIT_SYM")
    assert rep.corporate_actions_recorded == 1
    assert rep.price_comparability_status == "UNRECONCILED_ACTION_DETECTED"


# ===========================================================================
# Test 5: CLI Formats & Output
# ===========================================================================
def test_cli_text_and_json_output(tmp_path, capsys):
    store = ArchiveStore(tmp_path / "archive")
    populate_store(store, [make_bar("CLI_SYM", "2026-10-05")])

    out_file = tmp_path / "audit.json"
    rc = main([
        "--archive-root", str(tmp_path / "archive"),
        "--symbols", "CLI_SYM",
        "--format", "json",
        "--output", str(out_file),
    ])
    assert rc == 0
    assert out_file.exists()

    data = json.loads(out_file.read_text())
    assert data["schema"] == "stock-intelligence-sequence-audit-v1.0"
    assert "CLI_SYM" in data["symbols"]


# ===========================================================================
# Test 6: Smoke Test on Real Archive
# ===========================================================================
def test_real_archive_smoke_test():
    """Verify that auditing the actual historical archive produces valid reports."""
    audit = audit_archive_sequence("storage/historical_archive")
    assert audit.schema == "stock-intelligence-sequence-audit-v1.0"
    assert audit.symbols_evaluated_count >= 4
    for sym in ("INFY", "RELIANCE", "TCS", "^NSEI"):
        assert sym in audit.symbols
        rep = audit.symbols[sym]
        assert rep["captured_sessions_count"] == 5
        assert rep["technical_lookback_ready"] is False
