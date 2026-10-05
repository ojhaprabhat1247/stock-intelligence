# Capture Operations & Reliability V1

Makes the verified daily bar capture (`VERIFIED_DAILY_BAR_CAPTURE_V1_REPORT.md`) safe to run unattended
from Windows Task Scheduler. Capture semantics are unchanged: `daily_bar_capture.py`, `store.py`,
`models.py`, `validation.py`, `ingestion.py`, `market_archive.py`, `app/data` and `app/backtesting` are
byte-identical to the merged baseline `936ffa7` (enforced by `test_capture_rules_and_archive_core_unchanged`).

## New and changed files

| File | Purpose |
|---|---|
| `app/historical_data/capture_lock.py` | Cross-process single-writer lock scoped to the archive root |
| `app/historical_data/capture_runner.py` | Runs capture under the lock, full archive verify first, exit code 3, `--ops-log`, deterministic `--symbols-file` |
| `app/historical_data/capture_status.py` | Read-only health/status command and missed-session gap detector |
| `app/historical_data/capture_schedule.py` | Generates Task Scheduler definitions (quoted command lines) |
| `config/capture_symbols.example.txt` | Example symbol list (RELIANCE, TCS, INFY); the real `config/capture_symbols.txt` is gitignored |
| `scripts/windows/*.ps1` | `install_daily_capture_tasks.ps1`, `remove_daily_capture_tasks.ps1`, `run_daily_capture.ps1`, shared `capture_common.ps1` |
| `tests/test_capture_operations.py` | 60 tests |
| `validate_capture_operations.py`, `capture_operations_real_validation.json` | Safe real validation and its output |
| `.gitignore` | Adds `config/capture_symbols.txt` and `logs/` |

## Lock design

- Files: `<archive-root>/locks/capture.lock` (OS lock target) and `<archive-root>/locks/capture.owner.json`
  (metadata: `lock_id`, `pid`, `hostname`, `started_at`, `purpose`; no secrets, no environment).
- Liveness comes from a non-blocking OS file lock: `fcntl.flock(LOCK_EX|LOCK_NB)` on POSIX,
  `msvcrt.locking(LK_NBLCK)` on Windows. The kernel releases it when the holder exits or crashes, so an
  active holder can never be judged stale by age or guesswork.
- The runner acquires the lock after argument/config validation and **before** constructing providers,
  verifying or writing the archive. It is held for the full capture (records, manifests, receipt) and released
  in `finally` on normal exit and on exceptions.
- Contended lock: the second process exits **2** with `outcome: CAPTURE_ALREADY_RUNNING` and the holder's
  pid/hostname/started_at/purpose. It calls no provider and writes nothing (the owner file is not touched).
- Leftover owner file with the OS lock free (holder crashed):
  - recovered only if the file is readable, recorded on **this** host, and its pid is **not running**;
    the old owner file is moved (never deleted) to `locks/stale/<lock_id>.json`, and the run reports
    `recovered_stale_lock`.
  - unreadable/malformed owner file, another host, a still-running pid, or an already preserved stale record:
    fail closed with `CAPTURE_LOCK_AMBIGUOUS`, exit **3**, nothing modified. An operator inspects `locks/`.
  - OS locking unavailable (e.g. unsupported filesystem): `CAPTURE_LOCK_AMBIGUOUS`, exit 3.
- The lock adds a check; it does not replace any. Before capturing, the runner now runs the full
  `ArchiveStore.verify()` (records, quarantine, manifests). Corruption exits **3** (`ARCHIVE_CORRUPT`) with no
  provider call and no receipt. `DailyBarCapture`'s own corruption checks are unchanged.

## Exit codes (`capture_runner`)

| Code | Meaning |
|---|---|
| 0 | Completed: every symbol `ARCHIVED` or safe `DUPLICATE` |
| 1 | Partial / retry-worthy (some symbols rejected, unavailable or in conflict) |
| 2 | Blocked: policy/systemic reason, invalid config (`CONFIG_INVALID`), invalid settlement delay, `CAPTURE_ALREADY_RUNNING`, internal error |
| 3 | Archive corruption or lock ambiguity |

Failures are never mapped to 0.

## Symbol configuration

- `--symbols-file` lines: one symbol per line, `#` comments, BOM/CRLF tolerated, case-normalised, sorted and
  de-duplicated, so the same set in any order produces the same request.
- Rejected before the lock or any provider call (exit 2, `CONFIG_INVALID`): unreadable file, no symbols,
  invalid symbol text, or a benchmark (`^...`) inside the file.
- Benchmarks stay explicit through `--benchmarks ^NSEI`. No production universe is hard-coded.

## Operational logging

- `--ops-log PATH` appends one canonical JSON line per invocation: `started_at`, `finished_at`, `exit_code`,
  `outcome`, `run_id`, `session_date`, `receipt` path, `counts`, `systemic_reasons`, `results`
  (symbol -> [outcome, reason]), `provider_failures` (reason codes), `provider`, `verify_providers`,
  `recovered_stale_lock`, and the lock holder when contended.
- Unexpected exceptions are logged as `CAPTURE_INTERNAL_ERROR:<ExceptionType>` only; exception text (which
  could echo provider payloads or credentials) is never written. Provider responses are not logged.
- `run_daily_capture.ps1` additionally appends stdout/stderr to `logs\capture\daily_capture_YYYY-MM-DD.log`
  with start/end markers and the exit code. Receipts in `<archive-root>/capture_runs/` remain authoritative.

## Status command

```
python -m app.historical_data.capture_status --symbols-file config\capture_symbols.txt --benchmarks ^NSEI
python -m app.historical_data.capture_status --format text
```

Read-only (creates, repairs, locks and backfills nothing). Reports archive integrity and record counts,
receipt count and corrupt receipts, last receipt (status, provider, counts, systemic reasons), last attempted
session, last session with a verified bar, last fully captured session, calendar readiness, latest completed
NSE session, per-session coverage, gaps, consecutive missed/partial sessions and lock state. Symbols default to
the last receipt's request when none are given.

Only `VERIFIED_POINT_IN_TIME` bars carrying the forward-capture `verification_basis` count. Current-only
downloads are reported separately (`current_only_bars`) and never count as captured.

| Status | Rule (exit code) |
|---|---|
| `CORRUPT` | archive verify fails or a receipt fails its checksum (3) |
| `BLOCKED` | calendar cannot resolve the latest completed session and the next session (missing/unverified calendar, unscheduled special session), or the last run for the pending session was blocked by a non-timing systemic reason (2) |
| `NO_HISTORY` | no receipts and no forward-captured bars (1) |
| `HEALTHY` | most recent settled session is fully captured (0) |
| `PARTIAL` | most recent settled session is missing some symbols, or no session has settled yet and capture is still pending (1) |
| `STALE` | most recent settled session was missed entirely (1) |

## Missed-session detection

- Sessions come from the verified calendar (`get_previous_trading_day`), walking back from the latest
  completed session to the first tracked session (first receipt or forward-captured bar), up to `--lookback`
  (default 10). Holidays and weekends never appear, so they are never reported as missed.
- Windows use `session_bounds`: close + 60 min to the next session's open, so special sessions use their
  calendar close (e.g. 19:15 close -> COMPLETE/PENDING judged from 20:15). Unscheduled special sessions are
  `TIMING_UNRESOLVED`, never missed.
- Per session: `COMPLETE`, `PENDING` (window not closed), `PARTIAL` (window closed, some symbols missing) or
  `MISSED` (window closed, nothing captured), with `captured_symbols`, `missing_symbols` and attempt run ids.
- Detection only. A missed session can never become verified later; nothing is backfilled.

## Retry behaviour

Both scheduled attempts may run. Proven by tests through the CLI:
- 17:30 archives -> 21:00 returns `DUPLICATE`, exit 0, bar file bytes unchanged, no new manifest.
- 17:30 receives Yahoo's empty close -> `REJECTED/INCOMPLETE_OHLC`, exit 1; 21:00 receives the complete row ->
  `ARCHIVED`, exit 0, one record whose `observed_at` is the 21:00 run's clock.
- Concurrent runs are serialised by the lock; the loser exits 2 without writing.

## Windows installation

From the repository root in a normal (non-admin) PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config\capture_symbols.example.txt config\capture_symbols.txt   # then edit
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\install_daily_capture_tasks.ps1
# optional: -Benchmarks "^NSEI" -Provider YAHOO -ArchiveRoot storage\historical_archive -IncludeWeekends
```

- Registers `\StockIntelligence\StockIntelligence-DailyBarCapture-1730` and `-2100`, weekly Mon-Fri at
  17:30 and 21:00 IST (converted to the machine's local time; the installer refuses if conversion shifts the
  weekday). Runs as the current user while logged on (`LogonType Interactive`, `RunLevel Limited`), so no admin
  rights and no stored password. `StartWhenAvailable` runs a missed trigger after wake; the job itself rejects
  sessions whose window expired. `MultipleInstances IgnoreNew`, 1 hour time limit.
- Re-running the installer replaces both tasks (`-Force`).
- Task arguments contain only paths, provider name and benchmarks (generated by
  `capture_schedule.task_definitions`, every path quoted, quotes/control characters rejected).
- `run_daily_capture.ps1` uses `.venv\Scripts\python.exe` when present (else `python` on PATH), runs from the
  repository root, creates the log directory, and exits with the Python exit code.
- Angel One: set its credentials as user environment variables on that machine and install with
  `-Provider ANGEL_ONE`; nothing is stored in scripts, tasks or logs.

Manual run / status:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\run_daily_capture.ps1
.\.venv\Scripts\python.exe -m app.historical_data.capture_status --symbols-file config\capture_symbols.txt --benchmarks ^NSEI --format text
```

## Removal

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\remove_daily_capture_tasks.ps1
```

Removes both tasks if present (safe to re-run). Archive, receipts and logs are left untouched.

## Real safe validation (2026-10-06 02:06 IST, no credentials)

From `validate_capture_operations.py` (full output in `capture_operations_real_validation.json`):
- Empty temporary archive: `NO_HISTORY`, latest completed session 2026-10-05, calendar ready, 0 verified bars,
  0 receipts, lock `FREE`, no files created.
- Lock contention: with a subprocess holding the lock on a temporary archive, the runner exited 2 with
  `CAPTURE_ALREADY_RUNNING`, reported holder purpose `validation-holder`, and wrote no records.
- Real capture through the locked runner (Yahoo; RELIANCE, TCS, INFY from the example config + `^NSEI`):
  session 2026-10-05, exit 1, 0 archived / 0 duplicate / 4 rejected (`INCOMPLETE_OHLC`: Yahoo still had no
  close), receipt written, one ops-log line written.
- Status on the existing validation archive (`storage/historical_archive`, gitignored): `PARTIAL`;
  latest session 2026-10-05 `PENDING` (window open until the 2026-10-06 09:15 open), 0 verified bars,
  4 receipts, all four symbols missing, no missed sessions yet, lock `FREE`. If no complete row is captured
  before the open, the next status reports 2026-10-05 as `MISSED` (`STALE`). No successful capture is claimed.

PowerShell 7.4.6 (Linux) was used to syntax-check all four scripts and to execute `run_daily_capture.ps1` from
a directory with spaces against a stub Python (test 21). Task registration (`Register-ScheduledTask`) needs
Windows and was **not** executed here.

## Known limitations

- Task Scheduler registration has not been run on a real Windows machine; only script parsing, command
  generation and the run script were exercised.
- Tasks run only while the user is logged on (no stored password); a logged-off or asleep machine past the
  next session's open misses that session permanently.
- Weekday-only by default: the 2026-11-08 (Sunday) Muhurat session needs `-IncludeWeekends` once the calendar
  has its times; weekend runs are harmless (duplicate or blocked).
- Stale-lock recovery requires the same hostname; locks from another host (e.g. a shared network archive) need
  manual inspection.
- Status symbol coverage uses the symbols given (or the last receipt's request); changing the list changes
  what counts as missing.
- No 2027 calendar yet: from late December the capture job and status report `BLOCKED` until it is added.

## Tests (exact counts)

| Command | Result |
|---|---|
| `pytest tests/test_capture_operations.py -q` | 60 passed (58 passed, 2 skipped without PowerShell) |
| `pytest tests/test_daily_bar_capture.py -q` | 93 passed |
| `pytest tests/test_historical_archive.py -q` | 55 passed |
| `pytest tests/test_backtesting_replay.py tests/test_backtesting_evaluation.py -q` | 69 passed |
| forecast / valuation / discovery / technical_v2 / fundamental | 140 / 131 / 42 / 78 / 42 passed |
| `pytest -q` | 1846 passed, 6 warnings (pre-existing), up from 1786 |
| `python -m compileall app -q` | exit 0 |
| `git diff --check` | clean |

Required-case mapping (`tests/test_capture_operations.py`):

| # | Case | Test(s) |
|---|---|---|
| 1 | First process acquires lock | `test_first_process_acquires_lock_with_safe_metadata` |
| 2 | Second process blocked | `test_second_process_is_blocked_while_first_holds_lock`, `test_concurrent_processes_only_one_acquires` |
| 3 | Released on success | `test_lock_released_on_success` |
| 4 | Released on exception | `test_lock_released_on_exception` |
| 5 | Active lock not deleted | `test_active_lock_is_never_deleted_or_modified` |
| 6 | Stale/dead process conservative | `test_dead_process_lock_is_preserved_then_recovered`, `test_foreign_host_or_live_pid_without_os_lock_fails_closed` |
| 7 | Ambiguous lock fails closed | `test_unreadable_lock_owner_fails_closed`, `test_os_lock_unavailable_fails_closed` |
| 8 | Status, no history | `test_status_no_history_is_read_only` |
| 9 | Status after success | `test_status_after_successful_capture` |
| 10 | Status after rejection | `test_status_after_rejected_capture` |
| 11 | Status after partial symbols | `test_status_after_partial_symbol_capture` |
| 12 | Corruption -> CORRUPT | `test_archive_corruption_reports_corrupt`, `test_corrupt_receipt_reports_corrupt`, `test_cli_corrupt_archive_exits_3_without_capturing` |
| 13 | Current-only not verified | `test_current_only_bars_are_not_counted_as_verified` |
| 14 | Gap: missed session | `test_gap_detector_finds_missed_session_and_skips_holiday` |
| 15 | Gap: partial-symbol session | `test_gap_detector_finds_partial_symbol_session` |
| 16 | Holiday not missed | `test_gap_detector_finds_missed_session_and_skips_holiday` (2026-10-02) |
| 17 | Special session from calendar | `test_special_session_windows_come_from_calendar`, `test_unscheduled_special_session_blocks_status` |
| 18 | Repeated scheduled capture idempotent | `test_repeated_scheduled_capture_is_idempotent` |
| 19 | 17:30 incomplete, 21:00 complete | `test_incomplete_1730_then_complete_2100_archives_once` |
| 20 | Duplicate retry adds no record | `test_duplicate_retry_does_not_add_record_or_manifest` |
| 21 | PowerShell command handles spaces | `test_task_definitions_quote_paths_with_spaces`, `test_task_definitions_reject_unsafe_values`, `test_run_script_handles_spaces_logs_and_preserves_exit_code`, `test_powershell_scripts_parse`, `test_task_names_match_powershell_scripts` |
| 22 | No secrets in generated command | `test_generated_commands_and_scripts_embed_no_secrets` |
| 23 | Deterministic symbols file | `test_symbols_file_parsing_is_deterministic` |
| 24 | Empty config rejected | `test_empty_or_invalid_config_rejected_before_lock_or_provider` |
| 25 | Benchmark explicit | `test_benchmarks_remain_explicit` |
| 26 | Logs exclude provider exception secrets | `test_ops_log_records_invocation_without_provider_secrets` |
| 27 | 60-minute minimum enforced | `test_sixty_minute_minimum_still_enforced_before_lock`, `test_scheduled_run_before_close_plus_sixty_archives_nothing` |
| 28-32 | Technical V2 / Decision / Discovery / Forecast / Valuation unchanged | `test_technical_v2_unchanged`, `test_decision_unchanged`, `test_discovery_unchanged`, `test_forecast_unchanged`, `test_valuation_unchanged` (vs `936ffa7`) |

## Policy matrix

```
Verified capture timing policy changed: NO
60-minute minimum changed: NO
Historical data backfilled as verified: NO
Concurrent archive writers allowed: NO
Secrets stored in scripts/logs: NO
Live trading added: NO
Production scoring/weights changed: NO
```
