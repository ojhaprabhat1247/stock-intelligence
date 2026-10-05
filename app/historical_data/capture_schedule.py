"""Windows Task Scheduler definitions for the daily capture job (generation only; nothing is registered here).

python -m app.historical_data.capture_schedule --repo-root "C:\\path with spaces\\stock-intelligence"

The tasks only invoke scripts/windows/run_daily_capture.ps1 at fixed IST times; holidays, special
sessions, session completion and the capture window are decided by the capture job itself.
Arguments contain paths, symbols-file location, benchmarks and provider name only, never credentials.
"""
import argparse
import json
import re
from subprocess import list2cmdline
import sys

from .models import SYMBOL_PATTERN

TASK_PATH = "\\StockIntelligence\\"
TASKS = (("StockIntelligence-DailyBarCapture-1730", "17:30"), ("StockIntelligence-DailyBarCapture-2100", "21:00"))
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
ALL_DAYS = WEEKDAYS + ("Saturday", "Sunday")
PROVIDER_PATTERN = re.compile(r"[A-Z][A-Z0-9_]{0,31}")


def _path(value, name):
    value = str(value).strip()
    if not value or any(c in value for c in '"\r\n\t\0'):
        raise ValueError(f"{name} must be a non-empty path without quotes or control characters")
    stripped = value.rstrip("\\/")
    # Keep drive/filesystem roots intact but never end a quoted argument with a backslash.
    return stripped if stripped and not stripped.endswith(":") else value.rstrip("\\") or value


def task_definitions(repo_root, *, symbols_file="config\\capture_symbols.txt", benchmarks=("^NSEI",),
                     provider="YAHOO", archive_root="storage\\historical_archive", log_dir="logs\\capture",
                     include_weekends=False):
    repo = _path(repo_root, "repo_root")
    benchmarks = [str(b).strip().upper() for b in benchmarks if str(b).strip()]
    for benchmark in benchmarks:
        if not benchmark.startswith("^") or not SYMBOL_PATTERN.fullmatch(benchmark):
            raise ValueError("benchmarks must be explicit index tickers such as ^NSEI")
    provider = str(provider).strip().upper()
    if not PROVIDER_PATTERN.fullmatch(provider):
        raise ValueError("invalid provider name")
    script = repo + "\\scripts\\windows\\run_daily_capture.ps1"
    arguments = ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script,
                 "-RepoRoot", repo, "-SymbolsFile", _path(symbols_file, "symbols_file"),
                 "-Provider", provider, "-ArchiveRoot", _path(archive_root, "archive_root"),
                 "-LogDir", _path(log_dir, "log_dir")]
    if benchmarks:
        arguments += ["-Benchmarks", ",".join(benchmarks)]
    return [{"name": name, "task_path": TASK_PATH, "time_ist": at,
             "days": list(ALL_DAYS if include_weekends else WEEKDAYS), "execute": "powershell.exe",
             "arguments": list2cmdline(arguments), "working_directory": repo} for name, at in TASKS]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Print Task Scheduler definitions for the daily capture job.")
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--symbols-file", default="config\\capture_symbols.txt")
    parser.add_argument("--benchmarks", default="^NSEI")
    parser.add_argument("--provider", default="YAHOO")
    parser.add_argument("--archive-root", default="storage\\historical_archive")
    parser.add_argument("--log-dir", default="logs\\capture")
    parser.add_argument("--include-weekends", action="store_true")
    args = parser.parse_args(argv)
    try:
        tasks = task_definitions(args.repo_root, symbols_file=args.symbols_file,
                                 benchmarks=args.benchmarks.split(","), provider=args.provider,
                                 archive_root=args.archive_root, log_dir=args.log_dir,
                                 include_weekends=args.include_weekends)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    print(json.dumps(tasks, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
