"""Unit and integration tests for System Doctor diagnostics and Control Center UI endpoints."""
import json
import os
from pathlib import Path
import urllib.request
import pytest

from app.cli import run_master_cli
from app.dashboard.server import ControlCenterServer
from app.execution.kill_switch import EmergencyKillSwitch
from app.operations.doctor import (
    CheckStatus,
    DiagnosticCheck,
    DiagnosticScorecard,
    SystemDoctor,
    run_doctor_cli,
)


def test_system_doctor_all_checks(tmp_path):
    archive_dir = tmp_path / "archive"
    storage_dir = tmp_path / "storage"

    doctor = SystemDoctor(archive_root=archive_dir, storage_dir=storage_dir)
    scorecard = doctor.run_diagnostics()

    assert scorecard.total_checks == 8
    assert len(scorecard.checks) == 8
    assert scorecard.passed_count >= 7
    assert scorecard.failed_count == 0
    assert scorecard.is_healthy is True

    d = scorecard.to_dict()
    assert d["total_checks"] == 8
    assert "checks" in d
    assert isinstance(d["checks"], list)
    assert json.dumps(d)  # JSON serializable


def test_doctor_check_runtime():
    doctor = SystemDoctor()
    chk = doctor.check_runtime()
    assert chk.name == "Runtime & Dependencies"
    assert chk.status == CheckStatus.PASS
    assert "python_version" in chk.details
    assert "numpy_version" in chk.details
    assert "pandas_version" in chk.details


def test_doctor_check_archive(tmp_path):
    archive_dir = tmp_path / "archive"
    doctor = SystemDoctor(archive_root=archive_dir)

    # 1. Empty archive
    chk1 = doctor.check_archive()
    assert chk1.status == CheckStatus.PASS
    assert chk1.details["file_count"] == 0

    # 2. Archive with parquet file
    archive_dir.mkdir(parents=True, exist_ok=True)
    sample_file = archive_dir / "INFY_daily.parquet"
    sample_file.write_bytes(b"PARQUET_TEST")

    chk2 = doctor.check_archive()
    assert chk2.status == CheckStatus.PASS
    assert chk2.details["file_count"] == 1
    assert chk2.details["symbols_count"] == 1


def test_doctor_check_calendar():
    doctor = SystemDoctor()
    chk = doctor.check_calendar()
    assert chk.name == "NSE Exchange Calendar"
    assert chk.status == CheckStatus.PASS
    assert chk.details["exchange"] == "NSE"
    assert "next_session" in chk.details


def test_doctor_check_broker_gateway():
    doctor = SystemDoctor()
    chk = doctor.check_broker_gateway()
    assert chk.name == "Broker Gateway (Angel One)"
    assert chk.status in (CheckStatus.PASS, CheckStatus.WARN)


def test_doctor_check_kill_switch_state(tmp_path):
    storage_dir = tmp_path / "storage"
    doctor = SystemDoctor(storage_dir=storage_dir)

    # 1. Normal operational state
    chk1 = doctor.check_kill_switch()
    assert chk1.status == CheckStatus.PASS
    assert chk1.details["is_halted"] is False

    # 2. Active emergency halt engaged
    ks = EmergencyKillSwitch(lockfile_path=storage_dir / "EMERGENCY_HALT.lock", audit_log_path=storage_dir / "audit.jsonl")
    ks.execute_kill(reason="TEST_DOCTOR_HALT", liquidate_positions=False)

    chk2 = doctor.check_kill_switch()
    assert chk2.status == CheckStatus.WARN
    assert chk2.details["reason"] == "TEST_DOCTOR_HALT"

    # Reset
    ks.reset_halt(reason="TEST_CLEARED")


def test_doctor_check_supervisor_daemon(tmp_path):
    storage_dir = tmp_path / "storage"
    pid_file = storage_dir / "supervisor.pid"
    doctor = SystemDoctor(storage_dir=storage_dir)

    # 1. Standby mode (no pid file)
    chk1 = doctor.check_supervisor_daemon()
    assert chk1.status == CheckStatus.PASS
    assert chk1.details["is_running"] is False

    # 2. Active daemon (current process pid)
    storage_dir.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(str(os.getpid()))

    chk2 = doctor.check_supervisor_daemon()
    assert chk2.status == CheckStatus.PASS
    assert chk2.details["is_running"] is True

    # 3. Stale daemon pid (invalid/dead pid)
    pid_file.write_text("99999999")
    chk3 = doctor.check_supervisor_daemon()
    assert chk3.status == CheckStatus.WARN
    assert chk3.details["is_running"] is False


def test_doctor_quantitative_models_sanity():
    doctor = SystemDoctor()
    chk = doctor.check_quantitative_models()
    assert chk.name == "Quantitative Model Sanity"
    assert chk.status == CheckStatus.PASS
    assert chk.details["optimal_sharpe"] > 0
    assert -1.0 <= chk.details["ensemble_composite_score"] <= 1.0


def test_doctor_cli_and_master_cli(tmp_path, capsys):
    archive_dir = tmp_path / "archive"
    storage_dir = tmp_path / "storage"

    # 1. Direct doctor CLI text report
    code1 = run_doctor_cli(["--archive", str(archive_dir), "--storage", str(storage_dir)])
    assert code1 == 0
    out1 = capsys.readouterr().out
    assert "SYSTEM DOCTOR DIAGNOSTICS" in out1
    assert "HEALTHY" in out1

    # 2. Doctor CLI JSON output
    code2 = run_doctor_cli(["--archive", str(archive_dir), "--storage", str(storage_dir), "--json"])
    assert code2 == 0
    out2 = capsys.readouterr().out
    data = json.loads(out2)
    assert data["is_healthy"] is True

    # 3. Master CLI doctor subcommand
    code3 = run_master_cli(["doctor", "--archive", str(archive_dir), "--storage", str(storage_dir)])
    assert code3 == 0


def test_dashboard_server_doctor_and_gateway_api(tmp_path):
    port = 8877
    archive_dir = tmp_path / "archive"
    server = ControlCenterServer(host="127.0.0.1", port=port, archive_root=archive_dir)
    server.start()
    base_url = f"http://127.0.0.1:{port}"

    try:
        # 1. GET /api/doctor
        with urllib.request.urlopen(f"{base_url}/api/doctor", timeout=5) as resp:
            assert resp.status == 200
            doc_data = json.loads(resp.read().decode("utf-8"))
            assert "is_healthy" in doc_data
            assert "checks" in doc_data
            assert len(doc_data["checks"]) == 8

        # 2. GET /api/gateway/status
        with urllib.request.urlopen(f"{base_url}/api/gateway/status", timeout=5) as resp:
            assert resp.status == 200
            gw_data = json.loads(resp.read().decode("utf-8"))
            assert "client_id" in gw_data
            assert "available_margin" in gw_data

        # 3. GET /api/status (includes kill_switch_info)
        with urllib.request.urlopen(f"{base_url}/api/status", timeout=5) as resp:
            assert resp.status == 200
            status_data = json.loads(resp.read().decode("utf-8"))
            assert "is_emergency_halted" in status_data
            assert "kill_switch_info" in status_data

        # 4. GET / (UI HTML includes doctor modal and kill switch banner)
        with urllib.request.urlopen(f"{base_url}/", timeout=5) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "kill-switch-banner" in html
            assert "doctor-modal" in html
            assert "System Doctor" in html

    finally:
        server.stop()
