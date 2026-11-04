"""Continuous background daemon loop and process supervisor for autonomous trading operations."""
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import signal
import sys
import time
from typing import Callable, Optional

from app.execution.kill_switch import EmergencyKillSwitch
from .engine import AutonomousSupervisor
from .state import SupervisorPhase, SupervisorEvent

logger = logging.getLogger(__name__)


class DaemonLockError(RuntimeError):
    """Raised when another daemon process already holds the supervisor lock."""
    pass


class AutonomousDaemonRunner:
    """Manages the lifecycle loop of the AutonomousSupervisor as a background daemon."""

    def __init__(
        self,
        supervisor: Optional[AutonomousSupervisor] = None,
        pid_file: Path = Path("storage/supervisor.pid"),
        market_interval_sec: float = 5.0,
        idle_interval_sec: float = 60.0,
        log_callback: Optional[Callable[[str], None]] = None,
    ):
        self.supervisor = supervisor or AutonomousSupervisor()
        self.pid_file = Path(pid_file)
        self.market_interval_sec = market_interval_sec
        self.idle_interval_sec = idle_interval_sec
        self.log_callback = log_callback or (lambda msg: print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"))
        self._running = False
        self._lock_acquired = False
        self.kill_switch = EmergencyKillSwitch()

    def acquire_lock(self) -> None:
        """Acquires a single-instance process lockfile."""
        if self.pid_file.exists():
            try:
                old_pid = int(self.pid_file.read_text().strip())
                if self._is_process_alive(old_pid):
                    raise DaemonLockError(f"Another supervisor daemon is already running (PID: {old_pid}).")
            except (ValueError, OSError):
                pass

        self.pid_file.parent.mkdir(parents=True, exist_ok=True)
        self.pid_file.write_text(str(os.getpid()))
        self._lock_acquired = True

    def release_lock(self) -> None:
        """Removes the PID lockfile upon shutdown."""
        if self._lock_acquired and self.pid_file.exists():
            try:
                self.pid_file.unlink()
            except OSError:
                pass
            self._lock_acquired = False

    def _is_process_alive(self, pid: int) -> bool:
        """Checks if a process with the given PID is currently active."""
        if pid == os.getpid():
            return True
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def stop(self) -> None:
        """Signals the daemon loop to stop cleanly."""
        self._running = False

    def run(self, max_ticks: Optional[int] = None) -> int:
        """Executes the continuous monitoring and dispatch loop."""
        self.acquire_lock()
        self._running = True
        ticks_processed = 0

        try:
            signal.signal(signal.SIGINT, lambda s, f: self.stop())
            signal.signal(signal.SIGTERM, lambda s, f: self.stop())
        except (ValueError, AttributeError):
            pass

        self.log_callback(f"Autonomous Trading Supervisor Daemon started (PID: {os.getpid()}).")

        try:
            while self._running:
                # 1. Inspect Emergency Kill-Switch Failsafe
                if self.kill_switch.is_halted():
                    halt_info = self.kill_switch.get_halt_info()
                    self.log_callback(
                        f"[HALTED] Emergency Kill-Switch is active ({halt_info.get('reason')}). Operations suspended."
                    )
                    time.sleep(min(5.0, self.idle_interval_sec))
                    continue

                ev = self.supervisor.step()
                ticks_processed += 1

                self.log_callback(
                    f"Tick #{ticks_processed:04d} | Phase: {ev.phase.value:<22} | "
                    f"Action: {ev.action_taken:<24} | Active Equity: INR {self.supervisor.state.portfolio_equity:,.2f}"
                )

                if max_ticks is not None and ticks_processed >= max_ticks:
                    self.log_callback(f"Reached requested tick limit ({max_ticks}). Stopping daemon.")
                    break

                # Adaptive sleep interval based on active phase
                if ev.phase == SupervisorPhase.INTRADAY_SURVEILLANCE:
                    sleep_time = self.market_interval_sec
                elif ev.phase in (SupervisorPhase.MARKET_OPEN_EXECUTION, SupervisorPhase.POST_MARKET_SETTLEMENT):
                    sleep_time = 1.0
                else:
                    sleep_time = self.idle_interval_sec

                # Sleep with interruptible check
                sleep_start = time.time()
                while self._running and (time.time() - sleep_start < sleep_time):
                    time.sleep(min(0.5, sleep_time))

        except Exception as e:
            self.log_callback(f"[FATAL] Daemon encountered unexpected error: {e}")
            raise
        finally:
            self.release_lock()
            self.log_callback("Autonomous Trading Supervisor Daemon shut down cleanly.")

        return 0
