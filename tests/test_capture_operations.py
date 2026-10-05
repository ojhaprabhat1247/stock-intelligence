"""Capture operations: archive lock, status/gap detection, config, scheduler commands, retry safety, logs."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pandas as pd
import pytest

from app.backtesting.models import utc
from app.historical_data import ArchiveStore, RecordType
from app.historical_data import capture_lock, capture_runner, capture_schedule, capture_status
from app.historical_data import daily_bar_capture as capture_module
from app.historical_data.capture_lock import ALREADY_RUNNING, LOCK_AMBIGUOUS, ArchiveLock, CaptureLockError
from app.historical_data.daily_bar_capture import CaptureReason as R
from app.historical_data.market_archive import MarketArchive, bars_from_current_download
from test_daily_bar_capture import AFTER_CLOSE, SESSION, Clock, FakeProvider, row, rows, run, special, write_calendar

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "936ffa7"
SECRET = "SECRET-TOKEN-7f3a"
HOLDER = """
import sys
from app.historical_data.capture_lock import ArchiveLock, CaptureLockError
try:
    lock = ArchiveLock(sys.argv[1], "test-holder").acquire()
except CaptureLockError as error:
    print(error.reason, flush=True)
    sys.exit(4)
print("ready", flush=True)
sys.stdin.readline()
lock.release()
"""


@pytest.fixture(autouse=True)
def calendar_dir(tmp_path, monkeypatch):
    directory = tmp_path / "calendars"
    monkeypatch.setattr("app.data.calendar_cache.CACHE_DIR", directory)
    write_calendar(directory)
    return directory


@pytest.fixture
def root(tmp_path):
    return tmp_path / "archive root"


def holder(root):
    process = subprocess.Popen([sys.executable, "-c", HOLDER, str(root)], cwd=ROOT, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, text=True, env={**os.environ, "PYTHONPATH": str(ROOT)})
    assert process.stdout.readline().strip() == "ready"
    return process


def finish(process):
    process.stdin.write("\n")
    process.stdin.flush()
    assert process.wait(timeout=30) == 0


def owner_file(root):
    return root / "locks" / "capture.owner.json"


def cli(monkeypatch, start, provider_factory=None):
    monkeypatch.setattr(capture_module, "utc_now", Clock(start))
    calls = []

    def factory(name, benchmarks):
        calls.append(name)
        return provider_factory(name) if provider_factory else FakeProvider(name)
    monkeypatch.setattr(capture_runner, "adapter", factory)
    return calls


def printed(capsys):
    return json.loads(capsys.readouterr().out)


def dead_pid():
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


# ---- 1-7: single-writer lock ---------------------------------------------------------------------------------

def test_first_process_acquires_lock_with_safe_metadata(root):
    with ArchiveLock(root, "daily-bar-capture:NSE") as lock:
        owner = json.loads(owner_file(root).read_text(encoding="utf-8"))
        assert owner == lock.owner and owner["pid"] == os.getpid() and owner["purpose"] == "daily-bar-capture:NSE"
        assert set(owner) == {"lock_id", "pid", "hostname", "started_at", "purpose"}
        assert utc(owner["started_at"]) and owner["hostname"] == capture_lock.hostname()


def test_second_process_is_blocked_while_first_holds_lock(root, monkeypatch, capsys):
    process = holder(root)
    try:
        with pytest.raises(CaptureLockError) as raised:
            ArchiveLock(root, "second").acquire()
        assert raised.value.reason == ALREADY_RUNNING and raised.value.holder["purpose"] == "test-holder"
        calls = cli(monkeypatch, AFTER_CLOSE)
        assert capture_runner.main(["--symbols", "TCS", "--archive-root", str(root)]) == 2
        summary = printed(capsys)
        assert summary["outcome"] == ALREADY_RUNNING and summary["lock_holder"]["purpose"] == "test-holder"
        assert not calls and not (root / "capture_runs").exists() and not (root / "records").exists()
    finally:
        finish(process)


def test_concurrent_processes_only_one_acquires(root):
    root.mkdir(parents=True)
    script = HOLDER.replace('sys.stdin.readline()', 'import time; time.sleep(2)')
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    processes = [subprocess.Popen([sys.executable, "-c", script, str(root)], cwd=ROOT, stdout=subprocess.PIPE,
                                  text=True, env=env) for _ in range(4)]
    outputs = sorted(p.communicate(timeout=60)[0].strip() for p in processes)
    assert outputs.count("ready") == 1 and outputs.count(ALREADY_RUNNING) == 3


def test_lock_released_on_success(root):
    with ArchiveLock(root, "one"):
        pass
    assert not owner_file(root).exists()
    with ArchiveLock(root, "two") as lock:
        assert lock.recovered_stale is None


def test_lock_released_on_exception(root, monkeypatch, capsys):
    with pytest.raises(RuntimeError):
        with ArchiveLock(root, "boom"):
            raise RuntimeError("fail")
    assert not owner_file(root).exists()
    ArchiveLock(root, "after").acquire().release()

    def broken(name):
        raise RuntimeError("provider construction failed")
    cli(monkeypatch, AFTER_CLOSE, broken)
    assert capture_runner.main(["--symbols", "TCS", "--archive-root", str(root)]) == 2
    assert printed(capsys)["systemic_reasons"] == [f"{R.INTERNAL_ERROR}:RuntimeError"]
    assert not owner_file(root).exists()
    ArchiveLock(root, "after-cli").acquire().release()


def test_active_lock_is_never_deleted_or_modified(root):
    process = holder(root)
    try:
        before = owner_file(root).read_bytes()
        for _ in range(3):
            with pytest.raises(CaptureLockError):
                ArchiveLock(root, "intruder").acquire()
        assert owner_file(root).read_bytes() == before and not (root / "locks" / "stale").exists()
    finally:
        finish(process)


def test_dead_process_lock_is_preserved_then_recovered(root, monkeypatch, capsys):
    stale = {"lock_id": "deadbeef", "pid": dead_pid(), "hostname": capture_lock.hostname(),
             "started_at": "2026-10-05T12:00:00+00:00", "purpose": "crashed"}
    owner_file(root).parent.mkdir(parents=True)
    owner_file(root).write_text(json.dumps(stale), encoding="utf-8")
    cli(monkeypatch, AFTER_CLOSE)
    assert capture_runner.main(["--symbols", "TCS", "--archive-root", str(root)]) == 0
    assert printed(capsys)["recovered_stale_lock"] == "deadbeef"
    assert json.loads((root / "locks" / "stale" / "deadbeef.json").read_text(encoding="utf-8")) == stale
    assert not owner_file(root).exists()


@pytest.mark.parametrize("content", ["{not json", json.dumps({"pid": 1}), "",
    json.dumps({"lock_id": "x", "pid": "12", "hostname": "h", "started_at": "t", "purpose": "p"})])
def test_unreadable_lock_owner_fails_closed(root, monkeypatch, capsys, content):
    owner_file(root).parent.mkdir(parents=True)
    owner_file(root).write_text(content, encoding="utf-8")
    calls = cli(monkeypatch, AFTER_CLOSE)
    assert capture_runner.main(["--symbols", "TCS", "--archive-root", str(root)]) == 3
    assert printed(capsys)["outcome"] == LOCK_AMBIGUOUS and not calls
    assert owner_file(root).read_text(encoding="utf-8") == content and not (root / "records").exists()


@pytest.mark.parametrize("change", [{"hostname": "another-host"}, {"pid": os.getppid()}])
def test_foreign_host_or_live_pid_without_os_lock_fails_closed(root, change):
    owner = {"lock_id": "abc", "pid": dead_pid(), "hostname": capture_lock.hostname(),
             "started_at": "2026-10-05T12:00:00+00:00", "purpose": "other", **change}
    owner_file(root).parent.mkdir(parents=True)
    owner_file(root).write_text(json.dumps(owner), encoding="utf-8")
    with pytest.raises(CaptureLockError) as raised:
        ArchiveLock(root, "next").acquire()
    assert raised.value.reason == LOCK_AMBIGUOUS and json.loads(owner_file(root).read_text())["lock_id"] == "abc"


def test_os_lock_unavailable_fails_closed(root, monkeypatch):
    import errno

    def unsupported(handle):
        raise OSError(errno.ENOLCK, "no locks")
    monkeypatch.setattr(capture_lock, "_os_lock", unsupported)
    with pytest.raises(CaptureLockError) as raised:
        ArchiveLock(root, "x").acquire()
    assert raised.value.reason == LOCK_AMBIGUOUS


def test_status_reports_lock_state_read_only(root):
    assert capture_status.capture_status(root, now=utc(AFTER_CLOSE))["lock"]["state"] == "FREE"
    process = holder(root)
    try:
        assert capture_lock.owner_state(root)["state"] == "HELD"
    finally:
        finish(process)
    assert not root.joinpath("capture_runs").exists()


# ---- 8-17: status and gap detection ---------------------------------------------------------------------------

def status(root, now, symbols=("TEST",)):
    return capture_status.capture_status(root, symbols, now=utc(now))


def test_status_no_history_is_read_only(root):
    report = status(root, AFTER_CLOSE)
    assert report["status"] == "NO_HISTORY" and report["latest_completed_session"] == SESSION
    assert report["calendar"]["ready"] and report["archive"]["verified_forward_capture_bars"] == 0
    assert not root.exists()


def test_status_after_successful_capture(root):
    run(ArchiveStore(root), FakeProvider())
    report = status(root, "2026-10-05T18:00:00+05:30")
    assert report["status"] == "HEALTHY" and report["latest_session"]["state"] == "COMPLETE"
    assert report["last_fully_captured_session"] == SESSION == report["last_attempted_session"]
    assert report["last_receipt"]["status"] == "COMPLETED" and report["last_receipt"]["primary_provider"] == "FAKE"
    assert report["archive"]["bar_records"] == 1 and report["receipts"]["count"] == 1
    assert capture_status.EXIT_CODES[report["status"]] == 0


def test_status_after_rejected_capture(root):
    incomplete = [row("2026-10-01"), row(SESSION)]
    incomplete[1]["close"] = None
    run(ArchiveStore(root), FakeProvider(data={"TEST": incomplete}))
    pending = status(root, "2026-10-05T18:00:00+05:30")
    assert pending["status"] == "PARTIAL" and pending["latest_session"]["state"] == "PENDING"
    assert pending["last_receipt"]["counts"]["REJECTED"] == 1 and pending["last_session_with_verified_bar"] is None
    expired = status(root, "2026-10-06T10:00:00+05:30")
    assert expired["status"] == "STALE" and expired["gaps"]["missed_sessions"] == [SESSION]


def test_status_after_partial_symbol_capture(root):
    run(ArchiveStore(root), FakeProvider(errors={"BBB": RuntimeError("down")}), symbols=("AAA", "BBB"))
    report = status(root, "2026-10-06T10:00:00+05:30", ("AAA", "BBB"))
    assert report["status"] == "PARTIAL" and report["consecutive_missed_or_partial"] == 1
    assert report["gaps"]["partial_sessions"] == [{"session": SESSION, "missing_symbols": ["BBB"]}]


def test_archive_corruption_reports_corrupt(root, capsys):
    store = ArchiveStore(root)
    run(store, FakeProvider())
    path = store._file(RecordType.BAR, "TEST")
    path.write_bytes(path.read_bytes().replace(b'"close":100.0', b'"close":101.0', 1))
    assert status(root, "2026-10-05T18:00:00+05:30")["status"] == "CORRUPT"
    assert capture_status.main(["--archive-root", str(root), "--symbols", "TEST"]) == 3


def test_corrupt_receipt_reports_corrupt(root):
    receipt = run(ArchiveStore(root), FakeProvider())
    path = capture_module.receipt_path(root, receipt)
    path.write_text(path.read_text(encoding="utf-8").replace('"COMPLETED"', '"PARTIAL"'), encoding="utf-8")
    report = status(root, "2026-10-05T18:00:00+05:30")
    assert report["status"] == "CORRUPT" and report["receipts"]["corrupt"] == [path.name]


def test_current_only_bars_are_not_counted_as_verified(root):
    frame = pd.DataFrame({"Open": [99.5, 100.5], "High": [101., 102.], "Low": [98., 99.], "Close": [100., 101.],
                          "Volume": [1., 1.]}, index=pd.to_datetime(["2026-10-01", SESSION]))
    MarketArchive(ArchiveStore(root)).ingest(bars_from_current_download("TEST", frame, exchange="NSE", source="FAKE"),
                                            source="FAKE", now=utc(AFTER_CLOSE))
    report = status(root, "2026-10-05T18:00:00+05:30")
    assert report["status"] == "NO_HISTORY" and report["archive"]["current_only_bars"] == 2
    assert report["archive"]["verified_forward_capture_bars"] == 0 and report["last_session_with_verified_bar"] is None


def test_gap_detector_finds_missed_session_and_skips_holiday(root):
    run(ArchiveStore(root), FakeProvider(data={"TEST": rows("2026-10-01")}), "2026-10-01T17:00:00+05:30")
    report = status(root, "2026-10-06T17:00:00+05:30")
    assert [s["session"] for s in report["sessions"]] == ["2026-10-06", "2026-10-05", "2026-10-01"]
    assert [s["state"] for s in report["sessions"]] == ["PENDING", "MISSED", "COMPLETE"]
    assert report["gaps"]["missed_sessions"] == ["2026-10-05"] and report["status"] == "STALE"
    assert "2026-10-02" not in json.dumps(report["sessions"])  # Gandhi Jayanti holiday is not a missed session


def test_gap_detector_finds_partial_symbol_session(root):
    store = ArchiveStore(root)
    run(store, FakeProvider(data={"AAA": rows("2026-10-01"), "BBB": rows("2026-10-01")}),
        "2026-10-01T17:00:00+05:30", symbols=("AAA", "BBB"))
    run(store, FakeProvider(errors={"BBB": RuntimeError("down")}), symbols=("AAA", "BBB"))
    report = status(root, "2026-10-06T17:00:00+05:30", ("AAA", "BBB"))
    assert report["gaps"] == {"missed_sessions": [],
                              "partial_sessions": [{"session": SESSION, "missing_symbols": ["BBB"]}]}
    assert report["sessions"][-1]["state"] == "COMPLETE"


def test_special_session_windows_come_from_calendar(root, calendar_dir):
    write_calendar(calendar_dir, **special())
    run(ArchiveStore(root), FakeProvider(data={"TEST": rows("2026-11-08")}), "2026-11-08T20:16:00+05:30")
    report = status(root, "2026-11-08T21:00:00+05:30")
    assert report["latest_session"]["session"] == "2026-11-08"
    assert report["latest_session"]["close"] == "2026-11-08T19:15:00+05:30"
    assert report["latest_session"]["state"] == "COMPLETE" and report["status"] == "HEALTHY"


def test_unscheduled_special_session_blocks_status(root, calendar_dir):
    run(ArchiveStore(root), FakeProvider(data={"TEST": rows("2026-11-06")}), "2026-11-06T17:00:00+05:30")
    report = status(root, "2026-11-08T21:00:00+05:30")
    assert report["status"] == "BLOCKED" and report["calendar"]["reason"] == R.SPECIAL_SESSION_UNSCHEDULED


# ---- 18-20: retry safety ------------------------------------------------------------------------------------

def bar_lines(root, symbol="TEST"):
    path = ArchiveStore(root)._file(RecordType.BAR, symbol)
    return path.read_bytes() if path.exists() else b""


def test_repeated_scheduled_capture_is_idempotent(root, monkeypatch, capsys):
    cli(monkeypatch, "2026-10-05T17:30:00+05:30")
    assert capture_runner.main(["--symbols", "TEST", "--archive-root", str(root)]) == 0
    assert printed(capsys)["results"]["TEST"] == ["ARCHIVED", R.ARCHIVED]
    first = bar_lines(root)
    cli(monkeypatch, "2026-10-05T21:00:00+05:30")
    assert capture_runner.main(["--symbols", "TEST", "--archive-root", str(root)]) == 0
    assert printed(capsys)["results"]["TEST"] == ["DUPLICATE", R.DUPLICATE]
    assert bar_lines(root) == first and first.count(b"\n") == 1


def test_incomplete_1730_then_complete_2100_archives_once(root, monkeypatch, capsys):
    incomplete = [row("2026-10-01"), row(SESSION)]
    incomplete[1]["close"] = None
    cli(monkeypatch, "2026-10-05T17:30:00+05:30", lambda name: FakeProvider(name, data={"TEST": incomplete}))
    assert capture_runner.main(["--symbols", "TEST", "--archive-root", str(root)]) == 1
    assert printed(capsys)["results"]["TEST"] == ["REJECTED", R.INCOMPLETE_OHLC] and bar_lines(root) == b""
    cli(monkeypatch, "2026-10-05T21:00:00+05:30")
    assert capture_runner.main(["--symbols", "TEST", "--archive-root", str(root)]) == 0
    assert printed(capsys)["results"]["TEST"] == ["ARCHIVED", R.ARCHIVED]
    [record] = ArchiveStore(root).read(RecordType.BAR, "TEST")
    assert record.is_verified and utc(record.observed_at) >= utc("2026-10-05T21:00:00+05:30")


def test_duplicate_retry_does_not_add_record_or_manifest(root, monkeypatch, capsys):
    cli(monkeypatch, AFTER_CLOSE)
    capture_runner.main(["--symbols", "TEST", "--archive-root", str(root)])
    store = ArchiveStore(root)
    before = (bar_lines(root), len(store.manifests()))
    for start in ("2026-10-05T21:00:00+05:30", "2026-10-06T08:00:00+05:30"):
        cli(monkeypatch, start)
        assert capture_runner.main(["--symbols", "TEST", "--archive-root", str(root)]) == 0
    capsys.readouterr()
    assert (bar_lines(root), len(store.manifests())) == before and len(list((root / "capture_runs").iterdir())) == 3


def test_cli_corrupt_archive_exits_3_without_capturing(root, monkeypatch, capsys):
    store = ArchiveStore(root)
    run(store, FakeProvider())
    path = store._file(RecordType.BAR, "TEST")
    path.write_bytes(path.read_bytes() + b"garbage")
    calls = cli(monkeypatch, "2026-10-05T21:00:00+05:30")
    assert capture_runner.main(["--symbols", "TEST", "--archive-root", str(root)]) == 3
    assert printed(capsys)["outcome"] == "ARCHIVE_CORRUPT" and not calls
    assert len(list((root / "capture_runs").iterdir())) == 1


# ---- 21-22: Windows scheduler support -----------------------------------------------------------------------

WINDOWS_REPO = "C:\\Users\\Prabhat Ranjan\\My Projects\\stock-intelligence\\"


def test_task_definitions_quote_paths_with_spaces():
    tasks = capture_schedule.task_definitions(WINDOWS_REPO, symbols_file="D:\\cfg dir\\symbols.txt")
    assert [(t["name"], t["time_ist"]) for t in tasks] == list(capture_schedule.TASKS)
    assert all(t["days"] == list(capture_schedule.WEEKDAYS) for t in tasks)
    repo = WINDOWS_REPO.rstrip("\\")
    for task in tasks:
        args = task["arguments"]
        assert f'-File "{repo}\\scripts\\windows\\run_daily_capture.ps1"' in args
        assert f'-RepoRoot "{repo}"' in args and '-SymbolsFile "D:\\cfg dir\\symbols.txt"' in args
        assert '\\"' not in args and task["working_directory"] == repo and task["execute"] == "powershell.exe"
        assert "-Benchmarks ^NSEI" in args and "-Provider YAHOO" in args
    assert capture_schedule.task_definitions(WINDOWS_REPO, include_weekends=True)[0]["days"][-1] == "Sunday"


@pytest.mark.parametrize("bad", [{"repo_root": 'C:\\a"b'}, {"repo_root": "C:\\a\nb"}, {"benchmarks": ["NIFTY"]},
                                 {"provider": "YAHOO; rm"}, {"symbols_file": ""}])
def test_task_definitions_reject_unsafe_values(bad):
    values = {"repo_root": WINDOWS_REPO, **bad}
    with pytest.raises(ValueError):
        capture_schedule.task_definitions(values.pop("repo_root"), **values)


def test_task_names_match_powershell_scripts():
    common = (ROOT / "scripts/windows/capture_common.ps1").read_text(encoding="utf-8")
    for name, _ in capture_schedule.TASKS:
        assert f'"{name}"' in common
    assert f'"{capture_schedule.TASK_PATH}"' in common


def test_generated_commands_and_scripts_embed_no_secrets(monkeypatch, capsys):
    for key in ("ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_PASSWORD", "ANGEL_TOTP_SECRET"):
        monkeypatch.setenv(key, SECRET)
    assert capture_schedule.main(["--repo-root", WINDOWS_REPO]) == 0
    output = capsys.readouterr().out
    assert SECRET not in output and "ANGEL" not in output.upper()
    for script in (ROOT / "scripts/windows").glob("*.ps1"):
        text = script.read_text(encoding="utf-8")
        assert text.isascii()
        assert {line.split("=")[0].strip() for line in text.splitlines() if "$env:" in line} <= {
            "$env:PYTHONIOENCODING", "$env:PYTHONUTF8"}


PWSH = shutil.which("pwsh") or shutil.which("powershell")


@pytest.mark.skipif(PWSH is None, reason="PowerShell not installed")
def test_powershell_scripts_parse():
    for script in sorted((ROOT / "scripts/windows").glob("*.ps1")):
        command = ("$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile("
                   f"'{script}',[ref]$null,[ref]$e); if ($e) {{ $e | % {{ $_.ToString() }}; exit 1 }}")
        result = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command", command],
                                capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, (script.name, result.stdout, result.stderr)


@pytest.mark.skipif(PWSH is None or os.name == "nt", reason="needs PowerShell on a POSIX test host")
def test_run_script_handles_spaces_logs_and_preserves_exit_code(tmp_path):
    repo = tmp_path / "repo with spaces"
    shutil.copytree(ROOT / "scripts/windows", repo / "scripts/windows")
    (repo / "config").mkdir()
    (repo / "config/capture_symbols.txt").write_text("TCS\n", encoding="utf-8")
    fake = repo / ".venv/bin/python"
    fake.parent.mkdir(parents=True)
    fake.write_text('#!/bin/sh\nfor a in "$@"; do echo "ARG[$a]"; done\necho "to stderr" >&2\nexit 1\n')
    fake.chmod(0o755)
    env = {**os.environ, "ANGEL_PASSWORD": SECRET}
    result = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File",
                             str(repo / "scripts/windows/run_daily_capture.ps1"), "-RepoRoot", str(repo),
                             "-SymbolsFile", "config/capture_symbols.txt", "-ArchiveRoot", "storage/historical_archive",
                             "-LogDir", "logs/capture"], capture_output=True, text=True, env=env, timeout=120)
    assert result.returncode == 1, result.stderr
    [log] = (repo / "logs/capture").glob("daily_capture_*.log")
    text = log.read_text(encoding="utf-8-sig")
    assert "=== capture start" in text and "exit=1" in text and "to stderr" in text
    assert f"ARG[{repo / 'config/capture_symbols.txt'}]" in text and "ARG[--benchmarks]" in text
    assert f"ARG[{repo / 'logs/capture' / 'capture_ops.jsonl'}]" in text
    assert SECRET not in text + result.stdout + result.stderr


# ---- 23-27: config, benchmarks, logs, policy minimum --------------------------------------------------------

def test_symbols_file_parsing_is_deterministic(tmp_path):
    first, second = tmp_path / "a.txt", tmp_path / "b.txt"
    first.write_bytes("\ufeff# header\r\ntcs\r\nRELIANCE  # comment\r\n\r\nINFY\r\nTCS\r\n".encode("utf-8"))
    second.write_text("INFY\nreliance\ntcs\n", encoding="utf-8")
    assert capture_runner.load_symbols_file(first) == capture_runner.load_symbols_file(second) == ["INFY", "RELIANCE", "TCS"]
    example = capture_runner.load_symbols_file(ROOT / "config/capture_symbols.example.txt")
    assert example == ["INFY", "RELIANCE", "TCS"]


@pytest.mark.parametrize("content", ["", "# only comments\n\n", "TCS\nbad symbol!\n", "TCS\n^NSEI\n"])
def test_empty_or_invalid_config_rejected_before_lock_or_provider(tmp_path, monkeypatch, capsys, content):
    config = tmp_path / "symbols.txt"
    config.write_text(content, encoding="utf-8")
    calls = cli(monkeypatch, AFTER_CLOSE)
    root = tmp_path / "archive"
    assert capture_runner.main(["--symbols-file", str(config), "--archive-root", str(root)]) == 2
    assert printed(capsys)["outcome"] == "CONFIG_INVALID" and not calls and not root.exists()


def test_benchmarks_remain_explicit(tmp_path, monkeypatch, capsys):
    config = tmp_path / "symbols.txt"
    config.write_text("TCS\n", encoding="utf-8")
    cli(monkeypatch, AFTER_CLOSE)
    assert capture_runner.main(["--symbols-file", str(config), "--archive-root", str(tmp_path / "a")]) == 0
    assert list(printed(capsys)["results"]) == ["TCS"]
    cli(monkeypatch, AFTER_CLOSE)
    assert capture_runner.main(["--symbols-file", str(config), "--benchmarks", "^NSEI",
                                "--archive-root", str(tmp_path / "b")]) == 0
    assert list(printed(capsys)["results"]) == ["TCS", "^NSEI"]
    assert "^" not in (ROOT / "config/capture_symbols.example.txt").read_text(encoding="utf-8").split("Benchmarks")[0]


def test_ops_log_records_invocation_without_provider_secrets(root, tmp_path, monkeypatch, capsys):
    log = tmp_path / "logs" / "capture_ops.jsonl"
    errors = {"TEST": RuntimeError(f"auth failed token={SECRET}")}
    cli(monkeypatch, AFTER_CLOSE, lambda name: FakeProvider(name, errors=errors))
    assert capture_runner.main(["--symbols", "TEST,OK", "--archive-root", str(root), "--ops-log", str(log)]) == 1
    stdout = capsys.readouterr().out

    def leaking(name):
        raise RuntimeError(f"password={SECRET}")
    cli(monkeypatch, AFTER_CLOSE, leaking)
    assert capture_runner.main(["--symbols", "TEST", "--archive-root", str(root), "--ops-log", str(log)]) == 2
    stdout += capsys.readouterr().out
    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [line["exit_code"] for line in lines] == [1, 2]
    first = lines[0]
    assert {"started_at", "finished_at", "receipt", "counts", "systemic_reasons", "run_id"} <= set(first)
    assert first["counts"]["ARCHIVED"] == 1 and Path(first["receipt"]).exists()
    assert lines[1]["systemic_reasons"] == [f"{R.INTERNAL_ERROR}:RuntimeError"]
    receipts = "".join(p.read_text(encoding="utf-8") for p in (root / "capture_runs").iterdir())
    assert SECRET not in log.read_text(encoding="utf-8") + stdout + receipts


@pytest.mark.parametrize("minutes", ["0", "30", "59", "nan", "inf", "-1"])
def test_sixty_minute_minimum_still_enforced_before_lock(tmp_path, monkeypatch, minutes):
    calls = cli(monkeypatch, AFTER_CLOSE)
    root = tmp_path / "archive"
    with pytest.raises(SystemExit) as raised:
        capture_runner.main(["--symbols", "TCS", "--archive-root", str(root), f"--settlement-minutes={minutes}"])
    assert raised.value.code == 2 and not calls and not root.exists()


def test_scheduled_run_before_close_plus_sixty_archives_nothing(root, monkeypatch, capsys):
    cli(monkeypatch, "2026-10-05T16:29:58+05:30")
    assert capture_runner.main(["--symbols", "TEST", "--archive-root", str(root)]) == 2
    assert printed(capsys)["systemic_reasons"] == [R.SESSION_NOT_COMPLETED] and bar_lines(root) == b""


# ---- 28-32: production policy and core capture semantics untouched ------------------------------------------

def unchanged(*paths):
    names = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", BASELINE, *paths], cwd=ROOT).decode().split()
    assert names
    for name in names:
        old = subprocess.check_output(["git", "show", f"{BASELINE}:{name}"], cwd=ROOT)
        assert (ROOT / name).read_bytes().replace(b"\r\n", b"\n") == old.replace(b"\r\n", b"\n"), name


def test_technical_v2_unchanged():
    unchanged("app/technical_v2")


def test_decision_unchanged():
    unchanged("app/analysis/decision_engine.py", "app/analysis/risk_engine.py")


def test_discovery_unchanged():
    unchanged("app/discovery")


def test_forecast_unchanged():
    unchanged("app/forecasting")


def test_valuation_unchanged():
    unchanged("app/valuation")


def test_capture_rules_and_archive_core_unchanged():
    unchanged("app/historical_data/daily_bar_capture.py", "app/historical_data/store.py",
              "app/historical_data/models.py", "app/historical_data/validation.py",
              "app/historical_data/ingestion.py", "app/historical_data/market_archive.py", "app/data", "app/backtesting")
