"""CLI tool for controlling and inspecting the Autonomous Trading Supervisor."""
import argparse
from datetime import datetime, date, time
import json
from pathlib import Path
import sys

from app.daily_pipeline.scheduler import IST
from .engine import AutonomousSupervisor
from .state import SupervisorPhase


def run_supervisor_cli(args_list: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.supervisor.cli",
        description="Autonomous Trading Supervisor & Continuous Surveillance Engine.",
    )
    parser.add_argument("--archive", type=Path, default=Path("storage/historical_archive"), help="Path to archive")
    parser.add_argument("--symbols", type=str, default="INFY,RELIANCE,TCS", help="Symbols under supervision")
    parser.add_argument("--status", action="store_true", help="Print current supervisor status and exit")
    parser.add_argument("--step", action="store_true", help="Execute single supervisor tick step")
    parser.add_argument("--cycle", action="store_true", help="Run accelerated 5-phase daily cycle simulation")
    parser.add_argument("--dry-run", action="store_true", help="Execute in dry-run mode without modifying archive")

    args = parser.parse_args(args_list)

    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    supervisor = AutonomousSupervisor(
        archive_root=args.archive,
        symbols=symbols,
        dry_run=args.dry_run,
    )

    if args.cycle:
        print("=" * 70)
        print("AUTONOMOUS SUPERVISOR: ACCELERATED 5-PHASE DAILY CYCLE SIMULATION")
        print("=" * 70)

        # Wednesday 2026-10-28 simulated timeline
        sim_date = date(2026, 10, 28)
        timeline = [
            ("08:30:00 (Pre-Market Idle)", datetime.combine(sim_date, time(8, 30), tzinfo=IST)),
            ("09:05:00 (Pre-Market Order Staging)", datetime.combine(sim_date, time(9, 5), tzinfo=IST)),
            ("09:15:30 (Market Open Execution)", datetime.combine(sim_date, time(9, 15, 30), tzinfo=IST)),
            ("11:30:00 (Intraday Real-Time Surveillance)", datetime.combine(sim_date, time(11, 30), tzinfo=IST)),
            ("14:00:00 (Intraday Surveillance Tick 2)", datetime.combine(sim_date, time(14, 0), tzinfo=IST)),
            ("16:00:00 (Post-Market Daily Settlement & Auto-Heal)", datetime.combine(sim_date, time(16, 0), tzinfo=IST)),
            ("19:00:00 (Evening Off-Market Idle)", datetime.combine(sim_date, time(19, 0), tzinfo=IST)),
        ]

        for label, dt in timeline:
            ev = supervisor.step(now=dt, live_prices={"INFY": 1505.0, "RELIANCE": 2510.0, "TCS": 3520.0})
            print(f"[{label}] -> Phase: {ev.phase.value:<22} Action: {ev.action_taken}")

        print("=" * 70)
        print("SIMULATION CYCLE COMPLETED SUCCESSFULLY")
        print(f"Final Equity : INR {supervisor.state.portfolio_equity:,.2f}")
        print(f"Total Ticks  : {supervisor.state.surveillance_ticks}")
        print("=" * 70)
        return 0

    if args.step:
        ev = supervisor.step()
        print(json.dumps(ev.to_dict(), indent=2))
        return 0

    # Default: status view
    st = supervisor.state
    print("=" * 65)
    print("AUTONOMOUS TRADING SUPERVISOR - SYSTEM STANDING")
    print("=" * 65)
    print(f"Current Phase      : {st.current_phase.value}")
    print(f"Active Session     : {st.active_session}")
    print(f"Next Session       : {st.next_session}")
    print(f"Is Today Trading   : {'YES' if st.is_trading_day else 'NO'}")
    print(f"Morning Executed   : {'YES' if st.morning_orders_executed_today else 'PENDING'}")
    print(f"Daily Settlement   : {'COMPLETED' if st.daily_settlement_run_today else 'PENDING'}")
    print(f"Portfolio Equity   : INR {st.portfolio_equity:,.2f}")
    print(f"Active Positions   : {st.active_positions_count}")
    print(f"Surveillance Ticks : {st.surveillance_ticks}")
    print(f"Emergency Exits    : {st.emergency_exits_count}")
    print(f"Last Heartbeat     : {st.last_heartbeat}")
    print("=" * 65)
    return 0


if __name__ == "__main__":
    sys.exit(run_supervisor_cli())
