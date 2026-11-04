"""System Doctor diagnostic health-check engine for Stock Intelligence OS."""
import argparse
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
import json
import logging
import os
from pathlib import Path
import platform
import sys
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class CheckStatus(str, Enum):
    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"


@dataclass
class DiagnosticCheck:
    name: str
    status: CheckStatus
    message: str
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        return d


@dataclass
class DiagnosticScorecard:
    timestamp: str
    is_healthy: bool
    passed_count: int
    warn_count: int
    failed_count: int
    total_checks: int
    checks: List[DiagnosticCheck]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "is_healthy": self.is_healthy,
            "passed_count": self.passed_count,
            "warn_count": self.warn_count,
            "failed_count": self.failed_count,
            "total_checks": self.total_checks,
            "checks": [c.to_dict() for c in self.checks],
        }


class SystemDoctor:
    """Institutional system diagnostics and operational health-check verifier."""

    def __init__(
        self,
        archive_root: Path = Path("storage/historical_archive"),
        storage_dir: Path = Path("storage"),
    ):
        self.archive_root = Path(archive_root)
        self.storage_dir = Path(storage_dir)

    def check_runtime(self) -> DiagnosticCheck:
        """Validates Python runtime version and core dependencies."""
        py_ver = sys.version_info
        py_str = f"{py_ver.major}.{py_ver.minor}.{py_ver.micro}"
        if py_ver < (3, 10):
            return DiagnosticCheck(
                name="Runtime & Dependencies",
                status=CheckStatus.FAIL,
                message=f"Python version {py_str} is below minimum requirement 3.10+",
                details={"python_version": py_str},
            )

        try:
            import numpy as np
            import pandas as pd
            np_ver = np.__version__
            pd_ver = pd.__version__
        except ImportError as e:
            return DiagnosticCheck(
                name="Runtime & Dependencies",
                status=CheckStatus.FAIL,
                message=f"Missing core numerical dependency: {e}",
                details={"python_version": py_str},
            )

        return DiagnosticCheck(
            name="Runtime & Dependencies",
            status=CheckStatus.PASS,
            message=f"Python {py_str}, NumPy {np_ver}, Pandas {pd_ver} ({platform.system()})",
            details={
                "python_version": py_str,
                "numpy_version": np_ver,
                "pandas_version": pd_ver,
                "platform": platform.system(),
                "machine": platform.machine(),
            },
        )

    def check_archive(self) -> DiagnosticCheck:
        """Audits historical data archive integrity and write accessibility."""
        try:
            self.archive_root.mkdir(parents=True, exist_ok=True)
            test_file = self.archive_root / ".write_test.tmp"
            test_file.write_text("ok", encoding="utf-8")
            test_file.unlink()

            parquet_files = list(self.archive_root.glob("**/*.parquet"))
            csv_files = list(self.archive_root.glob("**/*.csv"))
            total_data_files = len(parquet_files) + len(csv_files)

            symbols = set()
            for p in parquet_files + csv_files:
                parts = p.name.split("_")
                if parts:
                    symbols.add(parts[0].upper())

            if total_data_files > 0:
                return DiagnosticCheck(
                    name="Historical Archive Integrity",
                    status=CheckStatus.PASS,
                    message=f"Archive verified: {total_data_files} files across {len(symbols)} symbol(s)",
                    details={
                        "archive_path": str(self.archive_root),
                        "file_count": total_data_files,
                        "symbols_count": len(symbols),
                    },
                )
            else:
                return DiagnosticCheck(
                    name="Historical Archive Integrity",
                    status=CheckStatus.PASS,
                    message=f"Archive directory accessible at {self.archive_root} (0 files ingested)",
                    details={
                        "archive_path": str(self.archive_root),
                        "file_count": 0,
                        "symbols_count": 0,
                    },
                )
        except Exception as e:
            return DiagnosticCheck(
                name="Historical Archive Integrity",
                status=CheckStatus.FAIL,
                message=f"Archive storage inaccessible or read-only: {e}",
                details={"archive_path": str(self.archive_root), "error": str(e)},
            )

    def check_calendar(self) -> DiagnosticCheck:
        """Verifies exchange calendar operational scheduling."""
        try:
            from app.daily_pipeline.scheduler import ExchangeScheduleManager

            scheduler = ExchangeScheduleManager("NSE")
            now_utc = datetime.now(timezone.utc)
            now_ist = scheduler.to_ist(now_utc)
            today = now_ist.date()
            is_trading = scheduler.is_trading_day(today)
            prev_sess = scheduler.get_previous_session(today) if not is_trading else today
            next_sess = scheduler.get_next_session(prev_sess)
            settlement_open = scheduler.is_settlement_window_open(now_utc)

            return DiagnosticCheck(
                name="NSE Exchange Calendar",
                status=CheckStatus.PASS,
                message=f"NSE schedule active: today trading={is_trading}, next session={next_sess}",
                details={
                    "exchange": "NSE",
                    "ist_time": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
                    "is_trading_day": is_trading,
                    "active_session": str(prev_sess),
                    "next_session": str(next_sess),
                    "settlement_window_open": settlement_open,
                },
            )
        except Exception as e:
            return DiagnosticCheck(
                name="NSE Exchange Calendar",
                status=CheckStatus.FAIL,
                message=f"Exchange calendar computation error: {e}",
                details={"error": str(e)},
            )

    def check_broker_gateway(self) -> DiagnosticCheck:
        """Inspects live broker API credentials and TOTP generation readiness."""
        try:
            from app.config.settings import AngelOneSettings

            try:
                settings = AngelOneSettings.from_env()
                has_creds = True
            except Exception:
                has_creds = False
                settings = None

            if has_creds and settings:
                import pyotp

                masked_client = (
                    settings.client_code[:4] + "****"
                    if len(settings.client_code) > 4
                    else "****"
                )
                try:
                    totp = pyotp.TOTP(settings.totp_secret).now()
                    valid_totp = len(totp) == 6 and totp.isdigit()
                except Exception:
                    valid_totp = False

                if valid_totp:
                    return DiagnosticCheck(
                        name="Broker Gateway (Angel One)",
                        status=CheckStatus.PASS,
                        message=f"SmartAPI credentials loaded, TOTP generated (Client: {masked_client})",
                        details={
                            "client_code": masked_client,
                            "has_api_key": bool(settings.api_key),
                            "has_mpin": bool(settings.mpin),
                            "totp_ready": True,
                            "live_ready": True,
                        },
                    )
                else:
                    return DiagnosticCheck(
                        name="Broker Gateway (Angel One)",
                        status=CheckStatus.WARN,
                        message=f"Credentials found but TOTP secret invalid (Client: {masked_client})",
                        details={
                            "client_code": masked_client,
                            "totp_ready": False,
                            "live_ready": False,
                        },
                    )
            else:
                return DiagnosticCheck(
                    name="Broker Gateway (Angel One)",
                    status=CheckStatus.PASS,
                    message="Credentials not configured in .env; sandbox simulation available",
                    details={"mode": "SANDBOX_SIMULATED", "live_ready": False},
                )
        except Exception as e:
            return DiagnosticCheck(
                name="Broker Gateway (Angel One)",
                status=CheckStatus.FAIL,
                message=f"Gateway check failed: {e}",
                details={"error": str(e)},
            )

    def check_notifications(self) -> DiagnosticCheck:
        """Checks local ledger directory and notification channels."""
        try:
            alerts_dir = self.storage_dir / "alerts"
            alerts_dir.mkdir(parents=True, exist_ok=True)
            test_file = alerts_dir / ".ledger_write_test.tmp"
            test_file.write_text("ok", encoding="utf-8")
            test_file.unlink()

            has_telegram = bool(os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"))
            has_discord = bool(os.getenv("DISCORD_WEBHOOK_URL"))
            has_email = bool(os.getenv("SMTP_HOST"))

            channels = ["LOCAL_FILE"]
            if has_telegram:
                channels.append("TELEGRAM")
            if has_discord:
                channels.append("DISCORD")
            if has_email:
                channels.append("EMAIL")

            return DiagnosticCheck(
                name="Notification Dispatcher",
                status=CheckStatus.PASS,
                message=f"Alert dispatch ready: {len(channels)} channel(s) available ({', '.join(channels)})",
                details={
                    "alerts_dir": str(alerts_dir),
                    "channels_available": channels,
                    "telegram_configured": has_telegram,
                    "discord_configured": has_discord,
                    "email_configured": has_email,
                },
            )
        except Exception as e:
            return DiagnosticCheck(
                name="Notification Dispatcher",
                status=CheckStatus.FAIL,
                message=f"Notification ledger storage inaccessible: {e}",
                details={"error": str(e)},
            )

    def check_kill_switch(self) -> DiagnosticCheck:
        """Verifies emergency kill-switch subsystem and lock status."""
        try:
            from app.execution.kill_switch import EmergencyKillSwitch

            lock_file = self.storage_dir / "EMERGENCY_HALT.lock"
            audit_file = self.storage_dir / "kill_switch_audit.jsonl"
            ks = EmergencyKillSwitch(lockfile_path=lock_file, audit_log_path=audit_file)

            is_halted = ks.is_halted()
            if is_halted:
                info = ks.get_halt_info()
                return DiagnosticCheck(
                    name="Emergency Kill-Switch",
                    status=CheckStatus.WARN,
                    message=f"EMERGENCY HALT IS CURRENTLY ACTIVE (Reason: {info.get('reason', 'UNKNOWN')})",
                    details=info,
                )
            else:
                return DiagnosticCheck(
                    name="Emergency Kill-Switch",
                    status=CheckStatus.PASS,
                    message="Kill-switch armed & operational (Normal Trading Operations)",
                    details={
                        "lockfile_path": str(lock_file),
                        "audit_log_path": str(audit_file),
                        "is_halted": False,
                    },
                )
        except Exception as e:
            return DiagnosticCheck(
                name="Emergency Kill-Switch",
                status=CheckStatus.FAIL,
                message=f"Kill-switch subsystem error: {e}",
                details={"error": str(e)},
            )

    def check_supervisor_daemon(self) -> DiagnosticCheck:
        """Audits autonomous trading supervisor daemon process state."""
        try:
            pid_file = self.storage_dir / "supervisor.pid"
            if pid_file.exists():
                try:
                    pid = int(pid_file.read_text().strip())
                    is_alive = False
                    if pid == os.getpid():
                        is_alive = True
                    else:
                        try:
                            os.kill(pid, 0)
                            is_alive = True
                        except OSError:
                            is_alive = False

                    if is_alive:
                        return DiagnosticCheck(
                            name="Supervisor Daemon Process",
                            status=CheckStatus.PASS,
                            message=f"Daemon active and running (PID: {pid})",
                            details={"pid": pid, "is_running": True, "pid_file": str(pid_file)},
                        )
                    else:
                        return DiagnosticCheck(
                            name="Supervisor Daemon Process",
                            status=CheckStatus.WARN,
                            message=f"Stale PID file detected for inactive process (PID: {pid})",
                            details={"pid": pid, "is_running": False, "pid_file": str(pid_file)},
                        )
                except Exception as ex:
                    return DiagnosticCheck(
                        name="Supervisor Daemon Process",
                        status=CheckStatus.WARN,
                        message=f"Invalid PID file content: {ex}",
                        details={"pid_file": str(pid_file)},
                    )
            else:
                return DiagnosticCheck(
                    name="Supervisor Daemon Process",
                    status=CheckStatus.PASS,
                    message="Daemon in standby / idle mode (ready to launch via master CLI)",
                    details={"is_running": False, "pid_file": str(pid_file)},
                )
        except Exception as e:
            return DiagnosticCheck(
                name="Supervisor Daemon Process",
                status=CheckStatus.FAIL,
                message=f"Supervisor daemon check error: {e}",
                details={"error": str(e)},
            )

    def check_quantitative_models(self) -> DiagnosticCheck:
        """Runs a micro-benchmark validating Ledoit-Wolf shrinkage and Alpha Ensemble."""
        try:
            t0 = time.perf_counter()
            import numpy as np
            import pandas as pd
            from app.optimization.models import OptimizationMethod, CovarianceEstimator
            from app.optimization.covariance import compute_covariance_matrix
            from app.optimization.engine import PortfolioOptimizer
            from app.ensemble.engine import AlphaEnsembleEngine
            from app.ensemble.models import AlphaSource, FactorSignal, MarketRegime

            # 1. Ledoit-Wolf Covariance Benchmark
            np.random.seed(42)
            dates = pd.bdate_range("2026-01-01", periods=30)
            ret_df = pd.DataFrame(
                {
                    "INFY": np.random.normal(0.0005, 0.015, 30),
                    "RELIANCE": np.random.normal(0.0007, 0.018, 30),
                    "TCS": np.random.normal(0.0004, 0.012, 30),
                },
                index=dates,
            )
            cov = compute_covariance_matrix(ret_df, estimator=CovarianceEstimator.LEDOIT_WOLF, annualize=True)
            if cov.shape != (3, 3) or not np.all(np.isfinite(cov)):
                raise ValueError("Ledoit-Wolf covariance calculation produced invalid matrix")

            # 2. Portfolio Optimizer Benchmark
            optimizer = PortfolioOptimizer()
            opt_res = optimizer.optimize(
                symbols=["INFY", "RELIANCE", "TCS"],
                expected_returns=ret_df.mean().values * 252,
                cov_matrix=cov,
                method=OptimizationMethod.MAX_SHARPE,
                total_capital=1_000_000.0,
            )
            if not np.isfinite(opt_res.expected_sharpe_ratio) or opt_res.expected_sharpe_ratio <= 0:
                raise ValueError(f"Optimizer returned non-finite Sharpe: {opt_res.expected_sharpe_ratio}")

            # 3. Alpha Ensemble Benchmark
            ensemble = AlphaEnsembleEngine()
            signals = [
                FactorSignal(AlphaSource.TECHNICAL_MOMENTUM, 0.5, 0.8, 5, "Technical test"),
                FactorSignal(AlphaSource.MULTI_HORIZON_FORECAST, 0.6, 0.85, 5, "Forecast test"),
                FactorSignal(AlphaSource.FUNDAMENTAL_VALUATION, 0.4, 0.7, 21, "Valuation test"),
                FactorSignal(AlphaSource.CATALYST_EVENT, 0.2, 0.6, 5, "Catalyst test"),
            ]
            dec = ensemble.evaluate("RELIANCE", signals=signals, explicit_regime=MarketRegime.BULL_TRENDING)
            if dec.composite_score < -1.0 or dec.composite_score > 1.0:
                raise ValueError(f"Ensemble composite score out of bounds: {dec.composite_score}")

            dt_ms = (time.perf_counter() - t0) * 1000.0

            return DiagnosticCheck(
                name="Quantitative Model Sanity",
                status=CheckStatus.PASS,
                message=f"Ledoit-Wolf, Max Sharpe & Alpha Ensemble benchmarks verified ({dt_ms:.1f}ms)",
                details={
                    "benchmark_elapsed_ms": round(dt_ms, 2),
                    "optimal_sharpe": round(opt_res.expected_sharpe_ratio, 3),
                    "ensemble_composite_score": round(dec.composite_score, 3),
                    "market_regime": dec.detected_regime.value,
                },
            )
        except Exception as e:
            return DiagnosticCheck(
                name="Quantitative Model Sanity",
                status=CheckStatus.FAIL,
                message=f"Quantitative model benchmark failed: {e}",
                details={"error": str(e)},
            )

    def run_diagnostics(self) -> DiagnosticScorecard:
        """Executes all 8 diagnostic checks and produces an institutional scorecard."""
        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

        checks = [
            self.check_runtime(),
            self.check_archive(),
            self.check_calendar(),
            self.check_broker_gateway(),
            self.check_notifications(),
            self.check_kill_switch(),
            self.check_supervisor_daemon(),
            self.check_quantitative_models(),
        ]

        passed = sum(1 for c in checks if c.status == CheckStatus.PASS)
        warned = sum(1 for c in checks if c.status == CheckStatus.WARN)
        failed = sum(1 for c in checks if c.status == CheckStatus.FAIL)
        total = len(checks)

        is_healthy = failed == 0

        return DiagnosticScorecard(
            timestamp=now_str,
            is_healthy=is_healthy,
            passed_count=passed,
            warn_count=warned,
            failed_count=failed,
            total_checks=total,
            checks=checks,
        )

    def print_report(self, scorecard: Optional[DiagnosticScorecard] = None) -> None:
        """Outputs an ASCII, CP1252-safe tabular diagnostics report."""
        if scorecard is None:
            scorecard = self.run_diagnostics()

        status_label = "HEALTHY (READY FOR OPERATIONS)" if scorecard.is_healthy else "UNHEALTHY (ATTENTION REQUIRED)"

        print("=" * 80)
        print("STOCK INTELLIGENCE ENTERPRISE OS - SYSTEM DOCTOR DIAGNOSTICS")
        print("=" * 80)
        print(f"Timestamp   : {scorecard.timestamp}")
        print(f"Health State: {status_label}")
        print(f"Scorecard   : {scorecard.passed_count} PASS, {scorecard.warn_count} WARN, {scorecard.failed_count} FAIL (Total: {scorecard.total_checks} Checks)")
        print("-" * 80)
        print(f"{'No.':<4}{'Diagnostic Check':<30}{'Status':<8}{'Message / Resolution'}")
        print("-" * 80)

        for i, check in enumerate(scorecard.checks, start=1):
            stat = check.status.value
            print(f"{i:<4}{check.name:<30}{stat:<8}{check.message}")

        print("=" * 80)


def run_doctor_cli(args_list: Optional[List[str]] = None) -> int:
    """CLI runner for python -m app.operations.doctor or python -m app.cli doctor."""
    parser = argparse.ArgumentParser(
        prog="python -m app.cli doctor",
        description="Stock Intelligence System Doctor Diagnostic Health-Check Engine",
    )
    parser.add_argument("--archive", type=Path, default=Path("storage/historical_archive"))
    parser.add_argument("--storage", type=Path, default=Path("storage"))
    parser.add_argument("--json", action="store_true", help="Output diagnostic scorecard in JSON format")
    parser.add_argument("--strict", action="store_true", help="Exit with non-zero code if any check is WARN or FAIL")

    args = parser.parse_args(args_list)

    doctor = SystemDoctor(archive_root=args.archive, storage_dir=args.storage)
    scorecard = doctor.run_diagnostics()

    if args.json:
        print(json.dumps(scorecard.to_dict(), indent=2))
    else:
        doctor.print_report(scorecard)

    if args.strict:
        return 0 if (scorecard.failed_count == 0 and scorecard.warn_count == 0) else 1
    return 0 if scorecard.is_healthy else 1


if __name__ == "__main__":
    sys.exit(run_doctor_cli())
