"""Opt-in Windows Task Scheduler definitions for broad-universe capture (generation only).

python -m app.historical_data.broad_capture_schedule --repo-root "C:\\path with spaces\\stock-intelligence"

Same two task names/times as the fixed-list schedule (capture_schedule, unchanged), so a machine
runs exactly one capture mode; selecting broad mode is an explicit re-registration with
install_daily_capture_tasks.ps1 -BroadUniverse -Provider ANGEL_ONE. The tasks run
run_daily_capture.ps1 -BroadUniverse, which invokes broad_capture_runner; no symbols file is used.
Arguments contain paths, batch size, benchmarks and provider name only, never credentials.
"""
import argparse
import json
from subprocess import list2cmdline
import sys

from .capture_schedule import ALL_DAYS, TASK_PATH, TASKS, WEEKDAYS, _path
from .models import SYMBOL_PATTERN

BROAD_PROVIDERS = ("ANGEL_ONE",)
DEFAULT_BATCH_SIZE = 50
MAX_BATCH_SIZE = 500
# The job stops itself at the next session open; this only bounds a hung process.
EXECUTION_LIMIT_HOURS = 12


def task_definitions(repo_root, *, benchmarks=("^NSEI",), provider="ANGEL_ONE", batch_size=DEFAULT_BATCH_SIZE,
                     archive_root="storage\\historical_archive", log_dir="logs\\capture", include_weekends=False):
    repo = _path(repo_root, "repo_root")
    benchmarks = [str(b).strip().upper() for b in benchmarks if str(b).strip()]
    for benchmark in benchmarks:
        if not benchmark.startswith("^") or not SYMBOL_PATTERN.fullmatch(benchmark):
            raise ValueError("benchmarks must be explicit index tickers such as ^NSEI")
    provider = str(provider).strip().upper()
    if provider not in BROAD_PROVIDERS:
        raise ValueError("broad-universe capture requires provider ANGEL_ONE")
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or not 1 <= batch_size <= MAX_BATCH_SIZE:
        raise ValueError(f"batch_size must be an integer between 1 and {MAX_BATCH_SIZE}")
    script = repo + "\\scripts\\windows\\run_daily_capture.ps1"
    arguments = ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script,
                 "-RepoRoot", repo, "-BroadUniverse", "-BatchSize", str(batch_size), "-Provider", provider,
                 "-ArchiveRoot", _path(archive_root, "archive_root"), "-LogDir", _path(log_dir, "log_dir")]
    if benchmarks:
        arguments += ["-Benchmarks", ",".join(benchmarks)]
    return [{"name": name, "task_path": TASK_PATH, "time_ist": at, "mode": "BROAD_UNIVERSE",
             "days": list(ALL_DAYS if include_weekends else WEEKDAYS), "execute": "powershell.exe",
             "arguments": list2cmdline(arguments), "working_directory": repo,
             "execution_limit_hours": EXECUTION_LIMIT_HOURS} for name, at in TASKS]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Print Task Scheduler definitions for broad-universe capture.")
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--benchmarks", default="^NSEI")
    parser.add_argument("--provider", default="ANGEL_ONE")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--archive-root", default="storage\\historical_archive")
    parser.add_argument("--log-dir", default="logs\\capture")
    parser.add_argument("--include-weekends", action="store_true")
    args = parser.parse_args(argv)
    try:
        tasks = task_definitions(args.repo_root, benchmarks=args.benchmarks.split(","), provider=args.provider,
                                 batch_size=args.batch_size, archive_root=args.archive_root, log_dir=args.log_dir,
                                 include_weekends=args.include_weekends)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    print(json.dumps(tasks, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
