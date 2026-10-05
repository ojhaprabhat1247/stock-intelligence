"""Safe real validation for capture operations: status on an empty archive, lock contention,
one real scheduled-style capture attempt through the locked runner, and status on the real archive.
Nothing is backfilled and no credentials are used."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from app.historical_data import capture_runner, capture_status
from app.historical_data.daily_bar_capture import utc_now

ROOT = Path(__file__).resolve().parent
SYMBOLS = ["RELIANCE", "TCS", "INFY"]
BENCHMARKS = ["^NSEI"]
HOLD = ("import sys; from app.historical_data.capture_lock import ArchiveLock; "
        "lock = ArchiveLock(sys.argv[1], 'validation-holder').acquire(); print('ready', flush=True); "
        "sys.stdin.readline(); lock.release()")


def runner(argv):
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = capture_runner.main(argv)
    return code, json.loads(buffer.getvalue())


def brief(report):
    keys = ("status", "latest_completed_session", "calendar", "configured_symbols", "last_attempted_session",
            "last_session_with_verified_bar", "last_fully_captured_session", "consecutive_missed_or_partial",
            "tracking_since", "gaps", "latest_session", "lock", "receipts")
    return {"archive": report.get("archive"), **{k: report.get(k) for k in keys}}


def main():
    archive = ROOT / capture_runner.DEFAULT_ROOT
    symbols_file = ROOT / "config" / "capture_symbols.example.txt"
    with tempfile.TemporaryDirectory() as temp:
        empty = brief(capture_status.capture_status(Path(temp) / "empty archive", SYMBOLS + BENCHMARKS))
        locked_root = Path(temp) / "locked archive"
        holder = subprocess.Popen([sys.executable, "-c", HOLD, str(locked_root)], cwd=ROOT, text=True,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        assert holder.stdout.readline().strip() == "ready"
        contended_code, contended = runner(["--symbols-file", str(symbols_file), "--archive-root", str(locked_root)])
        holder.communicate("\n", timeout=30)
        lock_behaviour = {"exit_code": contended_code, "outcome": contended["outcome"],
                          "holder_purpose": (contended.get("lock_holder") or {}).get("purpose"),
                          "archive_written": (locked_root / "records").exists()}
    before = brief(capture_status.capture_status(archive, SYMBOLS + BENCHMARKS))
    ops_log = ROOT / "logs" / "capture" / "capture_ops.jsonl"
    code, capture = runner(["--symbols-file", str(symbols_file), "--benchmarks", ",".join(BENCHMARKS),
                            "--archive-root", str(archive), "--ops-log", str(ops_log)])
    after = brief(capture_status.capture_status(archive, SYMBOLS + BENCHMARKS))
    summary = {"checked_at": utc_now().isoformat(), "empty_archive_status": empty, "lock_contention": lock_behaviour,
               "real_archive_status_before": before, "real_capture": {"exit_code": code, **capture},
               "real_archive_status_after": after}
    (ROOT / "capture_operations_real_validation.json").write_text(json.dumps(summary, indent=2, default=str) + "\n",
                                                                  encoding="utf-8")
    print(json.dumps({"empty": empty["status"], "lock": lock_behaviour, "capture_exit": code,
                      "capture_counts": capture.get("counts"), "capture_results": capture.get("results"),
                      "status_after": after["status"], "latest": after["latest_session"]}, indent=2, default=str))


if __name__ == "__main__":
    main()
