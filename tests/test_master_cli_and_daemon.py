"""Unit and integration tests for the unified Enterprise Master CLI and background daemon runner."""
import os
from pathlib import Path
import pytest

from app.cli import run_master_cli
from app.supervisor.daemon import AutonomousDaemonRunner, DaemonLockError
from app.supervisor.engine import AutonomousSupervisor


def test_master_cli_status():
    code = run_master_cli(["status"])
    assert code == 0


def test_master_cli_gateway():
    code = run_master_cli(["gateway", "--sandbox"])
    assert code == 0


def test_master_cli_optimize():
    code = run_master_cli(["optimize", "--dry-run", "--method", "MAX_SHARPE"])
    assert code == 0


def test_master_cli_pipeline_check_schedule():
    code = run_master_cli(["pipeline", "--check-schedule"])
    assert code == 0


def test_daemon_runner_ticks_and_shutdown(tmp_path):
    pid_file = tmp_path / "supervisor.pid"
    supervisor = AutonomousSupervisor(
        archive_root=tmp_path / "archive",
        dry_run=True,
    )
    logs = []
    runner = AutonomousDaemonRunner(
        supervisor=supervisor,
        pid_file=pid_file,
        market_interval_sec=0.05,
        idle_interval_sec=0.05,
        log_callback=lambda msg: logs.append(msg),
    )

    code = runner.run(max_ticks=2)
    assert code == 0
    assert len(logs) >= 2
    # Verify PID file was cleanly unlinked upon shutdown
    assert not pid_file.exists()


def test_daemon_runner_mutual_exclusion(tmp_path):
    pid_file = tmp_path / "supervisor.pid"
    # Write current process ID to simulate an active running daemon
    pid_file.write_text(str(os.getpid()))

    supervisor = AutonomousSupervisor(archive_root=tmp_path / "archive", dry_run=True)
    runner = AutonomousDaemonRunner(
        supervisor=supervisor,
        pid_file=pid_file,
    )

    # Attempting to acquire lock must raise DaemonLockError
    with pytest.raises(DaemonLockError) as exc_info:
        runner.acquire_lock()
    assert "already running" in str(exc_info.value)

    # Cleanup
    pid_file.unlink()
