"""Unified Enterprise Master CLI for the Stock Intelligence Platform."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import List, Optional

from app.daily_pipeline.scheduler import ExchangeScheduleManager
from app.execution.kill_switch import EmergencyKillSwitch
from app.execution.paper_broker import PaperBroker
from app.supervisor.engine import AutonomousSupervisor
from app.supervisor.daemon import AutonomousDaemonRunner


def run_master_cli(args_list: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Stock Intelligence OS: Autonomous Indian Equities Quantitative Intelligence & Trading Platform.",
    )
    subparsers = parser.add_subparsers(dest="subcommand", help="Operational Subcommands")

    # 1. status
    p_status = subparsers.add_parser("status", help="Print complete institutional standing and system diagnostics")
    p_status.add_argument("--archive", type=Path, default=Path("storage/historical_archive"))

    # 2. daemon
    p_daemon = subparsers.add_parser("daemon", help="Run the autonomous 5-phase trading supervisor daemon")
    p_daemon.add_argument("--archive", type=Path, default=Path("storage/historical_archive"))
    p_daemon.add_argument("--max-ticks", type=int, default=None, help="Stop after N ticks (default runs indefinitely)")
    p_daemon.add_argument("--market-interval", type=float, default=5.0, help="Market tick interval in seconds")
    p_daemon.add_argument("--idle-interval", type=float, default=60.0, help="Off-market idle interval in seconds")
    p_daemon.add_argument("--dry-run", action="store_true", help="Execute in dry-run mode without modifying archive")

    # 3. dashboard
    p_dash = subparsers.add_parser("dashboard", help="Start the interactive web control center (http://localhost:8000)")
    p_dash.add_argument("--host", type=str, default="127.0.0.1")
    p_dash.add_argument("--port", type=int, default=8000)

    # 4. pipeline
    p_pipe = subparsers.add_parser("pipeline", help="Run 15:45 IST daily operational staging and alert pipeline")
    p_pipe.add_argument("--archive", type=Path, default=Path("storage/historical_archive"))
    p_pipe.add_argument("--symbols", type=str, default="INFY,RELIANCE,TCS", help="Symbols to evaluate")
    p_pipe.add_argument("--dry-run", action="store_true")
    p_pipe.add_argument("--print-markdown", action="store_true")
    p_pipe.add_argument("--check-schedule", action="store_true")
    p_pipe.add_argument("--no-ensemble", action="store_true", help="Disable alpha signal ensemble")
    p_pipe.add_argument("--no-optimizer", action="store_true", help="Disable institutional portfolio optimizer")
    p_pipe.add_argument("--optimizer-method", type=str, default="MAX_SHARPE", help="Optimization method")
    p_pipe.add_argument("--regime", type=str, default=None, help="Explicit market regime override")

    # 5. optimize
    p_opt = subparsers.add_parser("optimize", help="Run institutional factor portfolio optimization & Ledoit-Wolf shrinkage")
    p_opt.add_argument("--symbols", type=str, default="INFY,RELIANCE,TCS")
    p_opt.add_argument("--method", type=str, default="MAX_SHARPE")
    p_opt.add_argument("--capital", type=float, default=1_000_000.0)
    p_opt.add_argument("--dry-run", action="store_true")

    # 6. simulate
    p_sim = subparsers.add_parser("simulate", help="Run quantitative portfolio strategy simulation with Indian market friction")
    p_sim.add_argument("--symbols", type=str, default="INFY,RELIANCE,TCS")
    p_sim.add_argument("--capital", type=float, default=1_000_000.0)
    p_sim.add_argument("--archive", type=Path, default=Path("storage/historical_archive"))

    # 7. backfill
    p_backfill = subparsers.add_parser("backfill", help="Audit and resolve missing historical daily bar sessions")
    p_backfill.add_argument("--archive", type=Path, default=Path("storage/historical_archive"))
    p_backfill.add_argument("--plan", action="store_true")
    p_backfill.add_argument("--execute", action="store_true")

    # 8. gateway
    p_gw = subparsers.add_parser("gateway", help="Test Angel One SmartAPI authentication and RMS margins")
    p_gw.add_argument("--sandbox", action="store_true", default=False, help="Run in sandbox simulated mode")
    p_gw.add_argument("--live", action="store_true", help="Connect to Live Angel One SmartAPI using .env credentials")

    # 9. ensemble
    p_ens = subparsers.add_parser("ensemble", help="Evaluate multi-horizon alpha signals with dynamic Bayesian regime weighting")
    p_ens.add_argument("--symbols", type=str, default="INFY,RELIANCE,TCS")
    p_ens.add_argument("--regime", type=str, default=None)
    p_ens.add_argument("--dry-run", action="store_true")

    # 10. kill-switch
    p_ks = subparsers.add_parser("kill-switch", help="Institutional emergency panic kill-switch")
    p_ks.add_argument("--reason", type=str, default="MANUAL_PANIC_KILL_SWITCH", help="Reason for emergency shutdown")
    p_ks.add_argument("--no-liquidate", action="store_true", help="Do not liquidate open positions, only cancel pending orders")
    p_ks.add_argument("--reset", action="store_true", help="Reset and clear active emergency halt")
    p_ks.add_argument("--status", action="store_true", help="Display current kill-switch status")

    # 11. doctor
    p_doc = subparsers.add_parser("doctor", help="Run institutional system doctor health checks & diagnostics")
    p_doc.add_argument("--archive", type=Path, default=Path("storage/historical_archive"))
    p_doc.add_argument("--storage", type=Path, default=Path("storage"))
    p_doc.add_argument("--json", action="store_true", help="Output diagnostic scorecard in JSON format")
    p_doc.add_argument("--strict", action="store_true", help="Exit with non-zero code if any check is WARN or FAIL")

    args = parser.parse_args(args_list)

    if not args.subcommand or args.subcommand == "status":
        return _cmd_status(getattr(args, "archive", Path("storage/historical_archive")))

    elif args.subcommand == "daemon":
        supervisor = AutonomousSupervisor(
            archive_root=args.archive,
            dry_run=args.dry_run,
        )
        runner = AutonomousDaemonRunner(
            supervisor=supervisor,
            market_interval_sec=args.market_interval,
            idle_interval_sec=args.idle_interval,
        )
        return runner.run(max_ticks=args.max_ticks)

    elif args.subcommand == "dashboard":
        from app.dashboard.server import ControlCenterServer
        print(f"Starting Stock Intelligence Control Center at http://{args.host}:{args.port} ...")
        srv = ControlCenterServer(host=args.host, port=args.port)
        srv.start()
        print("[READY] Control Center running. Press Ctrl+C to terminate.")
        try:
            import time
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            srv.stop()
            print("\nControl Center stopped.")
            return 0

    elif args.subcommand == "pipeline":
        from app.daily_pipeline.cli import run_daily_pipeline_cli
        p_args = []
        if args.dry_run:
            p_args.append("--dry-run")
        if args.print_markdown:
            p_args.append("--print-markdown")
        if args.check_schedule:
            p_args.append("--check-schedule")
        if args.no_ensemble:
            p_args.append("--no-ensemble")
        if args.no_optimizer:
            p_args.append("--no-optimizer")
        if args.optimizer_method:
            p_args.extend(["--optimizer-method", args.optimizer_method])
        if args.regime:
            p_args.extend(["--regime", args.regime])
        p_args.extend(["--archive", str(args.archive), "--symbols", args.symbols])
        return run_daily_pipeline_cli(p_args)

    elif args.subcommand == "optimize":
        from app.optimization.cli import run_optimization_cli
        opt_args = ["--symbols", args.symbols, "--method", args.method, "--capital", str(args.capital)]
        if args.dry_run:
            opt_args.append("--dry-run")
        return run_optimization_cli(opt_args)

    elif args.subcommand == "simulate":
        from app.simulation.cli import run_simulation_cli
        sim_args = ["--symbols", args.symbols, "--capital", str(args.capital), "--archive", str(args.archive)]
        return run_simulation_cli(sim_args)

    elif args.subcommand == "backfill":
        from app.historical_data.backfill_coordinator import run_backfill_cli
        bf_args = ["--archive", str(args.archive)]
        if args.plan:
            bf_args.append("--plan")
        if args.execute:
            bf_args.append("--execute")
        return run_backfill_cli(bf_args)

    elif args.subcommand == "gateway":
        from app.execution.angel_gateway import AngelOneExecutionGateway
        is_sandbox = not bool(args.live)
        gw = AngelOneExecutionGateway(sandbox_mode=is_sandbox)
        ok = gw.authenticate()
        standing = gw.get_account_standing()
        print("=" * 65)
        print("ANGEL ONE SMARTAPI GATEWAY DIAGNOSTICS")
        print("=" * 65)
        print(f"Authentication  : {'SUCCESS' if ok else 'FAILED'}")
        print(f"Client Code     : {standing.client_id}")
        print(f"Available Margin: INR {standing.available_margin:,.2f}")
        print(f"Used Margin     : INR {standing.used_margin:,.2f}")
        print(f"Total Equity    : INR {standing.total_balance:,.2f}")
        print(f"Live Connected  : {'YES (AUTHENTICATED WITH REAL BROKER)' if standing.is_live else 'SANDBOX SIMULATED'}")
        print("=" * 65)
        return 0 if ok else 1

    elif args.subcommand == "ensemble":
        from app.ensemble.cli import run_ensemble_cli
        ens_args = ["--symbols", args.symbols]
        if args.regime:
            ens_args.extend(["--regime", args.regime])
        if args.dry_run:
            ens_args.append("--dry-run")
        return run_ensemble_cli(ens_args)

    elif args.subcommand == "kill-switch":
        ks = EmergencyKillSwitch()
        if args.reset:
            ok = ks.reset_halt(reason=args.reason)
            print(f"[RESET] Emergency Kill-Switch cleared: {ok}")
            return 0 if ok else 1
        elif args.status:
            info = ks.get_halt_info()
            print("=" * 65)
            print("EMERGENCY KILL-SWITCH STATUS")
            print("=" * 65)
            print(f"Is Halted    : {'YES (EMERGENCY HALT ENGAGED)' if ks.is_halted() else 'NO (NORMAL OPERATIONS)'}")
            if ks.is_halted():
                print(f"Halted At    : {info.get('halted_at')}")
                print(f"Reason       : {info.get('reason')}")
                print(f"Triggered By : {info.get('triggered_by')}")
            print("=" * 65)
            return 0
        else:
            stat = ks.execute_kill(
                reason=args.reason,
                liquidate_positions=not args.no_liquidate,
            )
            print("=" * 65)
            print("EMERGENCY KILL-SWITCH EXECUTED!")
            print("=" * 65)
            print(f"Status              : HALTED")
            print(f"Reason              : {stat.reason}")
            print(f"Orders Cancelled    : {stat.cancelled_orders_count}")
            print(f"Positions Liquidated: {stat.liquidated_positions_count}")
            print(f"Audit Log           : {stat.audit_log_path}")
            print("=" * 65)
            return 0

    elif args.subcommand == "doctor":
        from app.operations.doctor import run_doctor_cli
        doc_args = ["--archive", str(args.archive), "--storage", str(args.storage)]
        if args.json:
            doc_args.append("--json")
        if args.strict:
            doc_args.append("--strict")
        return run_doctor_cli(doc_args)

    return 0


def _cmd_status(archive_root: Path) -> int:
    scheduler = ExchangeScheduleManager("NSE")
    now_utc = datetime.now(timezone.utc)
    now_ist = scheduler.to_ist(now_utc)
    today = now_ist.date()
    is_trading = scheduler.is_trading_day(today)
    prev_sess = scheduler.get_previous_session(today) if not is_trading else today
    next_sess = scheduler.get_next_session(prev_sess)
    broker = PaperBroker()
    sup = AutonomousSupervisor(archive_root=archive_root, paper_broker=broker, dry_run=True)
    ks = EmergencyKillSwitch()

    print("=" * 75)
    print("STOCK INTELLIGENCE ENTERPRISE OS - SYSTEM STANDING")
    print("=" * 75)
    print(f"Current System Clock : {now_ist.strftime('%Y-%m-%d %H:%M:%S IST')} (UTC {now_utc.strftime('%H:%M:%S')})")
    print(f"Exchange Calendar    : NSE (National Stock Exchange of India)")
    print(f"Is Today Trading Day : {'YES' if is_trading else 'NO (Weekend / Exchange Holiday)'}")
    print(f"Active Session       : {prev_sess}")
    print(f"Next Trading Session : {next_sess}")
    print(f"Settlement Open      : {'YES' if scheduler.is_settlement_window_open(now_utc) else 'NO (Window 15:45 - 23:59 IST)'}")
    print(f"Emergency Kill-Switch: {'HALTED (PROTECTIVE LOCK ACTIVE)' if ks.is_halted() else 'ARMED & OPERATIONAL'}")
    print("-" * 75)
    print("PORTFOLIO & CAPITAL ACCOUNTING:")
    print(f"Total Equity         : INR {broker.portfolio.total_equity:,.2f}")
    print(f"Available Cash       : INR {broker.portfolio.cash:,.2f} ({broker.portfolio.cash/broker.portfolio.total_equity*100:.1f}%)")
    print(f"Active Positions     : {len(broker.portfolio.positions)}")
    print(f"Queued MOO Orders    : {len(broker.orders)}")
    print("-" * 75)
    print("AUTONOMOUS SUPERVISOR ENGINE:")
    print(f"Operating Phase      : {sup.state.current_phase.value}")
    print(f"Morning Orders Exec  : {'YES' if sup.state.morning_orders_executed_today else 'PENDING'}")
    print(f"Daily Settlement Run : {'COMPLETED' if sup.state.daily_settlement_run_today else 'PENDING'}")
    print(f"Intraday Sentinel    : ACTIVE (Dynamic Trailing Stop: 3% from Peak)")
    print("=" * 75)
    return 0


if __name__ == "__main__":
    sys.exit(run_master_cli())
