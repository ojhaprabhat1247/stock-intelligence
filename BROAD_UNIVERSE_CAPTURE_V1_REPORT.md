# Broad-Universe Verified Daily Capture V1

Scales verified forward daily-bar capture from a fixed symbol list (RELIANCE, TCS, INFY) to the current
NSE cash-equity universe. The verified core is unchanged. Every verified bar still goes through
`DailyBarCapture -> HistoricalBarVersion -> MarketArchive -> ArchiveStore` into the one existing archive.

Base: `master` @ `3fa9da4`. Clock-ordering hotfix based on `master` @ `7207476` (PR #7 merge).

## Files

| File | Purpose |
|---|---|
| `app/historical_data/broad_capture_plan.py` | Capture universe, frozen `BroadCapturePlan`, canonical SHA256 identity, batching, checksummed plan/activation/checkpoint store, coverage derived from the archive, missing-symbol export |
| `app/historical_data/broad_capture_runner.py` | CLI and orchestration: lock, archive verify, session resolution, plan select/resume, serial paced batches, bounded retries, systemic stop, deadline re-check, JSON summary, ops log |
| `app/historical_data/broad_capture_status.py` | Read-only broad status (`HEALTHY/PARTIAL/STALE/BLOCKED/CORRUPT/NO_HISTORY`) |
| `app/historical_data/broad_capture_schedule.py` | Opt-in broad Task Scheduler definitions (ANGEL_ONE only) |
| `scripts/windows/run_daily_capture.ps1`, `install_daily_capture_tasks.ps1` | New opt-in `-BroadUniverse` / `-BatchSize` switches. Fixed-list mode is unchanged and remains the default. |
| `tests/test_broad_universe_capture.py` | 85 tests (fake provider + fake instrument master) |

Not modified: `daily_bar_capture.py`, `store.py`, `market_archive.py`, `capture_runner.py`, `capture_status.py`,
`capture_lock.py`, `capture_schedule.py`, `models.py`, `validation.py`, `ingestion.py`, all of `app/data/**`,
`app/backtesting/**`, and the scoring/decision/discovery/forecast/valuation/technical/fundamental/membership/
corporate-action/sector code. A test checks that no protected production path differs from `3fa9da4`
except the new broad modules.

## Architecture

```
UniverseService.load(mode="LIVE")  (AngelUniverseProvider + filter_instruments, unchanged)
   -> capture_universe()            narrow capture safety check, labelled current-only
   -> build_plan()                  frozen plan, canonical JSON + SHA256 plan_hash
   -> SessionPlanStore              capture_plans/<EXCHANGE>/<SESSION>/ (operational metadata only)
BroadCapture.run()  [ArchiveLock held for the whole run]
   store.verify() once -> resolve_session() -> select/resume plan
   benchmarks group, then batch 0..N-1 in plan order:
       pending = batch symbols with no archived verified forward-capture bar   (archive truth)
       deadline + manifest-chain check -> DailyBarCapture(...).run(pending)   (unchanged core)
       bounded retry of PROVIDER_UNAVAILABLE symbols only; systemic reason => stop
   coverage() re-derived from the archive -> checkpoint, JSON summary, --output-missing, ops log
```

Each batch is one ordinary `DailyBarCapture` run, so all of its rules still apply: verified-close clocks,
the 60-minute settlement minimum, the latest-completed-session restriction, calendar and special-session
checks, duplicate/conflict semantics and archive integrity. Its receipts are written under the plan's
`runs/<plan_hash>/` directory.

## Universe source

The universe is the existing production current universe: `UniverseService(AngelUniverseProvider(...)).load(mode="LIVE")`,
filtered by the existing `filter_instruments`. That logic drops non-NSE, inactive, derivative/expiry, ETF/ETN/fund,
non-equity, non-`EQ`-series and malformed instruments, rejects conflicting identities, and collapses identical
duplicates. `capture_universe()` then adds one narrow capture check (`broad-capture-eligibility-v1.1`): a symbol must
be exactly `<SYMBOL>-EQ` on NSE `EQ` with a token, and the identity must be unique on **both** symbol and token.
`filter_instruments` only groups by `(exchange, symbol)`, so it does not catch two different symbols that share one
Angel token. The capture check therefore groups candidates by symbol and by token, and excludes **every** candidate
involved in a collision (`CAPTURE_AMBIGUOUS_SYMBOL`, `CAPTURE_AMBIGUOUS_TOKEN`). No winner is chosen, so the result
and the exclusion counts do not depend on input order. It never guesses an instrument. No list is
scraped or maintained by hand. Benchmarks (`^NSEI` by default) are explicit, captured as their own group, and never
counted in the stock denominator. Benchmarks must be explicit index tickers (`^...`), so they cannot
collide with stock symbols.

Production uses one Angel instrument-master download per process. The universe and the capture adapter share it.

### Freshness clock ordering (hotfix after the first real run)

The first real `--plan-only` run returned `UNIVERSE_UNAVAILABLE` with
`STALE_OR_FUTURE_UNIVERSE_SNAPSHOT`. The Angel master was not stale. The runner read the clock (T0) **before**
calling `ProductionSources.universe()` and passed it as `evaluation_time`. On a cache miss,
`AngelInstrumentMaster.snapshot()` then downloads the master and stamps `fetched_at = T1` when the download
finishes, so `available_at (T1) > evaluation_time (T0)`. `UniverseService` correctly rejected that snapshot as
being from the future.

The fix changes only the caller. The universe loader now receives the clock itself, not a timestamp.
`ProductionSources.universe(clock)` calls `UniverseService(..., clock=clock).load(mode="LIVE")`, and
`UniverseService` reads that clock after `provider.load_current()` returns. The plan's `created_at` is also read
after the universe load. All of these are unchanged:
- the check `observed_at <= available_at <= evaluation time`;
- `max_age` (12 h);
- the `fetched_at` stamping;
- historical replay;
- `UniverseService` and `AngelInstrumentMaster`.

Tests inject a deterministic clock. A simulated download advances that clock and is stamped at completion, so a
slow cache miss is modelled without any wall-clock sleeps.

## Current universe is not historical membership

Every plan carries `universe_labels = ["CURRENT_OPERATIONAL_CAPTURE_UNIVERSE", "NOT_SURVIVORSHIP_FREE_EVIDENCE"]`,
the universe source `ANGEL_INSTRUMENT_MASTER`, and the snapshot's `CURRENT_ONLY_NOT_SURVIVORSHIP_FREE` status.
Plans live under `capture_plans/`, outside `records/`. Nothing in membership or replay reads them. A replay-mode
universe (`HISTORICAL_UNIVERSE_UNAVAILABLE`) is refused for capture. Historical replay membership still requires
verified Historical Membership V1 evidence.

## Plan identity

The identity contains: plan schema version, exchange, session date, provider, universe source, universe policy and
eligibility versions, universe content hash (instruments + exclusions), ordered symbols and their hash, symbol
count, plan kind (`FULL_CURRENT_UNIVERSE` or `LIMITED_TEST_PLAN` + limit), benchmarks, batch size, batch count,
batches, capture policy version (`capture schema : verification basis`), settlement minutes, session close and
capture-window deadline. `plan_hash = sha256(canonical_json(identity))`. Python `hash()` is never used (a test
checks this). Symbols are sorted, so input order does not matter. `created_at` and other metadata are stored
alongside the identity but outside the hash.

## Universe freeze and plan-change policy

```
capture_plans/<EXCHANGE>/<SESSION>/plans/<plan_hash>.json        write-once, checksummed manifest
capture_plans/<EXCHANGE>/<SESSION>/activations.jsonl             append-only, checksummed revision log
capture_plans/<EXCHANGE>/<SESSION>/checkpoints/<plan_hash>.json  checksummed, atomically replaced
capture_plans/<EXCHANGE>/<SESSION>/runs/<plan_hash>/             DailyBarCapture receipts
```

- If a run for the same session uses the same request settings (provider, batch size, limit, benchmarks,
  settlement), it resumes the active frozen plan. The universe is not reloaded (`universe_recomputed: false`). If
  the instrument master changes mid-session, the plan does not change. A new listing is not captured that session.
  The next session builds a new plan from the new universe version.
- If a run for the same session uses different settings, the universe is computed again and a new plan is created
  with a new hash. It is activated as an explicit new revision that records `superseded_plan_hash` and the reason.
  Plans are never silently reused or rewritten. Symbols already archived count as captured under every revision,
  so a revision never recaptures them or creates duplicate records.
- Any provider other than ANGEL_ONE is rejected before the lock is taken.
- A plan, activation or checkpoint file that is tampered with (including content with a recomputed checksum that
  no longer matches its plan hash), truncated, or orphaned (plans with no activation log) fails closed with
  `PLAN_STATE_CORRUPT`, exit 3. Nothing is repaired automatically.

No credentials, provider payloads or raw instrument rows are stored in plans, checkpoints or logs.

## Batching

`split_batches(symbols, batch_size)` produces contiguous fixed-size slices in plan order. Only the last batch may
be shorter. There is no overlap and no omission. `--batch-size` is configurable from 1 to 500 (default 50).
`--max-batches` stops cleanly with exit 1 after N batches that still have pending symbols, and the next run
continues from there.

## Resumability (archive truth)

Before each batch, the batch's pending set is recomputed as the plan symbols that have no archived
`VERIFIED_POINT_IN_TIME` bar for the session with basis
`FORWARD_CAPTURE_LATEST_COMPLETED_SESSION_AFTER_VERIFIED_CLOSE` from the plan's provider. The checkpoint records
attempts, invocations and per-symbol last outcomes only:
- A forged checkpoint that claims `ARCHIVED` for symbols that are not in the archive does not count them. They
  are recaptured and reported under `checkpoint_inconsistencies`.
- If the checkpoint is missing, a new one is built and coverage is reconstructed from the archive
  (`CHECKPOINT_MISSING_RECONSTRUCTED_FROM_ARCHIVE`).
- An invocation that was killed mid-run is marked `INTERRUPTED` on the next run.

Coverage, completion and status are always computed from the archive. A completed batch is skipped and its
record files are byte-identical after a resume.

## Interruption / restart

Tested with 120 symbols, batch size 25, and a crash in the middle of batch 2 (after batches 0 and 1 complete):
- the restart selects the same `plan_hash` and does not reload the universe;
- the 60 symbols already archived are skipped, and the provider is called only for the remaining 60;
- there are no duplicate records, and the bytes of batches 0 and 1 are unchanged;
- coverage reaches 100% (`COMPLETED`, exit 0);
- a third run fetches nothing.

The 17:30 / 21:00 schedule works the same way. The 21:00 run resumes or confirms the 17:30 work, and
`ArchiveLock` prevents the two from overlapping.

## Rate limiting / pacing

Provider calls are serial through a single `PacedAdapter`. There are no threads and no parallel writers. The
defaults are project choices, **not published Angel One limits**: 0.35 s between symbol requests and 2 s between
batches. Each pause must be between 0 and 60 s. At these defaults, about 2,000 symbols take roughly
2000 x (0.35 s + provider latency) + 40 x 2 s, which is about 15–25 minutes. The scheduler execution limit is 12 h,
and the capture window is also enforced.

## Retry policy

Only `PROVIDER_UNAVAILABLE` (timeouts and temporary API errors) is retried. `--max-attempts` defaults to 3 and is
capped at 5. Backoff is exponential, `retry_backoff_seconds * 2^(attempt-1)`, capped at 60 s. Retries cover only
the symbols that are still pending in that batch. Retry is never infinite and never a busy loop. If the provider
is still wholly unavailable after the last attempt, the run stops as systemic. Symbol-local reasons such as
unmapped instruments, incomplete OHLC or stale responses are not retried within a run.

## Systemic vs symbol-local failures

| Class | Examples | Behaviour |
|---|---|---|
| Symbol-local | `INSTRUMENT_UNMAPPED`, `NO_SESSION_ROW`, `INCOMPLETE_OHLC`, `STALE_RESPONSE`, conflicts | recorded, later symbols and batches continue, session PARTIAL |
| Transient | `PROVIDER_UNAVAILABLE` | bounded retry, then left missing or systemic if provider-wide |
| Systemic | auth/preflight failure, `PROVIDER_WIDE_FAILURE` after retries, `ARCHIVE_CORRUPT`, calendar unavailable/unverified, `CAPTURE_WINDOW_EXPIRED`, unexpected internal error | stop all further batches, exit 2 (3 for corruption/lock ambiguity) |

## Session deadline

The session, verified close and capture-window deadline (next session open) come from the existing
`resolve_session`. A run before close plus 60 minutes builds no plan and fetches nothing. The deadline is checked
before the benchmark group, before every batch and before every retry. Once it is reached, the run stops with
`CAPTURE_WINDOW_EXPIRED`, and `DailyBarCapture` independently refuses any bar outside the window. If the window
closes with symbols still missing, those symbols remain MISSED for that session. They are never backfilled later
as verified forward capture.

## Coverage semantics

`coverage()` reports universe size, requested, verified archived, duplicate, unavailable, rejected, conflict,
not attempted, missing, coverage %, completed/total batches, per-benchmark outcomes, missing reasons, first/last
attempt, the capture-window deadline and checkpoint inconsistencies. The stock denominator is the plan's
symbols, never the benchmarks. A session is `complete` only when every plan symbol and every required benchmark
is archived. `broad_universe_complete` is true only for a complete `FULL_CURRENT_UNIVERSE` plan. A `--limit` plan
reports `LIMITED_PLAN_COMPLETED` and can never claim full broad coverage. `--output-missing FILE` writes the
missing plan symbols in plan order, one per line, deterministically. An empty file means none are missing.

## Status

`python -m app.historical_data.broad_capture_status [--archive-root R] [--json] [--session-date D]` is read-only.
It takes no lock, makes no fetch, and does not create, repair or backfill anything.

| Status | Rule (exit) |
|---|---|
| `CORRUPT` | archive verify fails or plan state fails its checksum (3) |
| `BLOCKED` | the calendar cannot resolve the session, or the last run for the pending session stopped systemically (2) |
| `NO_HISTORY` | no broad plans (1) |
| `HEALTHY` | latest settled session's full plan is complete (0) |
| `PARTIAL` | latest settled session is partially captured, only a limited plan is complete, or capture is still pending (1) |
| `STALE` | a settled session's window closed with nothing captured (MISSED) (1) |

The fixed-list `capture_status` is unchanged and continues to work on the same archive.

## Windows scheduler

Fixed-list mode is still the default and is byte-identical in the generated commands (`capture_schedule.py` is
unchanged). Broad mode is opt-in:

```powershell
.\scripts\windows\install_daily_capture_tasks.ps1 -Provider ANGEL_ONE -BroadUniverse -BatchSize 50
```

Broad mode requires `-Provider ANGEL_ONE` and needs no symbols file. It uses the same task names, 17:30/21:00 IST
triggers, `StartWhenAvailable` and `MultipleInstances IgnoreNew`, with a 12 h execution limit. `run_daily_capture.ps1
-BroadUniverse` calls `app.historical_data.broad_capture_runner` with quoted paths, preserves the exit code, and
writes logs, `--ops-log` and `--output-missing` under `logs\capture`. Credentials still come only from the
environment / `.env`. An installed fixed-list task is not changed unless the installer is re-run with
`-BroadUniverse`.

## Archive performance

`ArchiveStore` keeps one JSONL file per symbol. `append` re-reads only that symbol's file. `verify()` scans the
whole archive.
- `store.verify()` runs once at run start, not per symbol or per batch, which avoids an O(N^2) cost.
- Before each batch, the run re-verifies the append-only manifest chain (`store.manifests()`). This is cheap: one
  line per ingest. Corruption detected mid-run stops further batches (exit 3).
- `archived_symbols` reads only the batch's own symbol files. `DailyBarCapture` verifies the files it touches.
- Final coverage reads each plan symbol's file once.

Synthetic timing (fake provider, zero pacing, this VM): 2,000 symbols in 40 batches took 19.9 s on the first run.
A rerun with everything already archived took 6.6 s, and status took 3.2 s. Real runtime is dominated by
pacing and provider latency.

## Exit codes (`broad_capture_runner`)

0 plan complete · 1 partial / max-batches / retry-worthy · 2 blocked (config, systemic, lock held, universe
unavailable, unsettled) · 3 archive or plan-state corruption, lock ambiguity.

## Validation scope

- **Synthetic (this PR, in Devin):** all broad tests use a fake Angel instrument master and fake provider. Devin
  has no Angel credentials, and no real Angel call was made.
- **User's already-proven real baseline (before this PR):** fixed-list `RELIANCE,TCS,INFY` + `^NSEI` with ANGEL_ONE
  archived 4 bars on 2026-10-06, a rerun produced 4 DUPLICATE, status was HEALTHY, and the Windows task returned 0.
- **Still required after merge (real machine):**

```bash
# 1. plan only (no writes, no fetch)
python -m app.historical_data.broad_capture_runner --provider ANGEL_ONE --batch-size 50 --benchmarks ^NSEI --plan-only
# 2. small limited plan
python -m app.historical_data.broad_capture_runner --provider ANGEL_ONE --batch-size 25 --benchmarks ^NSEI --limit 50
# 3. 100-200 symbols, stop after 2 batches, then resume
python -m app.historical_data.broad_capture_runner --provider ANGEL_ONE --batch-size 50 --benchmarks ^NSEI --limit 200 --max-batches 2
python -m app.historical_data.broad_capture_runner --provider ANGEL_ONE --batch-size 50 --benchmarks ^NSEI --limit 200 --output-missing logs\capture\missing.txt
# 4. resume / duplicate confirmation (same command again => 0 new records)
# 5. status
python -m app.historical_data.broad_capture_status
python -m app.historical_data.capture_status
# 6. scheduler broad mode
.\scripts\windows\install_daily_capture_tasks.ps1 -Provider ANGEL_ONE -BroadUniverse -BatchSize 50
Start-ScheduledTask -TaskName "<evening task name>"
```

A `--limit` run uses its own plan revision. Running the full universe the same session (without `--limit`)
activates a new full plan and skips the symbols already archived.

## Known limitations

- The pacing defaults are conservative guesses and have not been checked against Angel's published limits. Tune
  them after the first real run.
- A symbol whose fetch fails until the window closes stays MISSED for that session by design.
- If the instrument master is unavailable, the run is blocked (`UNIVERSE_UNAVAILABLE`). The previous session's
  universe is not reused.

## Tests required by the milestone

| # | Case | Test(s) |
|---|---|---|
| 1, 2 | deterministic ordering / plan hash | `test_plan_is_deterministic_sha256_and_independent_of_input_order_and_creation_time`, `test_any_identity_input_changes_plan_hash` |
| 3 | benchmarks excluded from stock universe | `test_benchmarks_stay_separate_from_stock_universe` |
| 4, 5 | derivatives / ambiguous excluded | `test_universe_reuses_production_eligibility_and_counts_exclusions`, `test_capture_eligibility_never_guesses_unkeyable_or_ambiguous_instruments`, `test_symbols_sharing_a_token_are_all_excluded_independent_of_order`, `test_shared_token_never_reaches_plan_manifest_or_provider` |
| 6 | current universe not historical membership | `test_historical_replay_universe_is_refused_for_capture`, labels asserted in `test_full_capture_...` |
| 7-9 | exact split, no omission, no duplication | `test_batches_are_fixed_size_ordered_without_overlap_or_omission` |
| 10 | batch_size validation | `test_invalid_batch_size_rejected`, `test_invalid_config_blocks_before_lock_universe_or_provider` |
| 11, 12 | manifest checksum / corrupt fails closed | `test_tampered_plan_with_recomputed_checksum_is_rejected`, `test_corrupt_plan_state_fails_closed` (5 cases) |
| 13, 14, 17 | same plan resumes, completed batch not rewritten, partial batch resumes | `test_interrupted_run_resumes_from_archive_truth_with_same_plan`, `test_max_batches_stops_cleanly_and_next_run_continues` |
| 15, 16 | archive truth beats checkpoint / no invented completion | `test_forged_checkpoint_cannot_invent_completion`, `test_missing_checkpoint_is_reconstructed_from_archive` |
| 18 | second run duplicates, no new records | `test_full_capture_...`, `test_existing_fixed_list_capture_and_broad_capture_share_one_archive` |
| 19, 20 | different universe / provider / settings | `test_universe_change_takes_effect_only_for_a_later_session`, `test_settings_change_creates_explicit_revision_and_never_recaptures`, `test_provider_is_part_of_plan_identity_and_other_providers_are_rejected`, `test_yahoo_is_not_a_production_broad_provider` |
| 21 | frozen plan vs instrument-master change | `test_interrupted_run_...` (NEWLISTING), `test_universe_change_takes_effect_only_for_a_later_session` |
| 22 | symbol-local failure continues | `test_symbol_local_failures_do_not_stop_the_universe` |
| 23 | transient retry bounded | `test_transient_failure_retried_with_bounded_backoff_then_archived`, `test_persistent_transient_failure_stops_after_max_attempts_and_continues`, `test_backoff_is_capped`, `test_unbounded_or_invalid_operational_limits_rejected` |
| 24 | auth failure stops | `test_authentication_failure_is_systemic_and_never_retried`, `test_provider_wide_outage_stops_all_further_batches` |
| 25 | calendar failure stops | `test_calendar_failure_blocks_before_plan_or_fetch` |
| 26 | archive corruption stops | `test_archive_corruption_before_run_blocks_everything`, `test_archive_corruption_mid_run_stops_further_batches` |
| 27, 28 | window expiry stops, no bar after deadline | `test_window_expiry_between_batches_stops_and_never_archives_after_deadline`, `test_window_expiry_during_backoff_prevents_retry`, `test_unsettled_session_creates_no_plan_and_fetches_nothing` |
| 29 | lock contention | `test_held_lock_blocks_broad_run_without_writing` |
| 30-33 | coverage, benchmark separation, benchmark failure, missing | `test_full_capture_...`, `test_benchmark_failure_is_visible_and_keeps_session_incomplete`, `test_symbol_local_failures_...` |
| 34 | `--output-missing` deterministic | `test_missing_symbols_export_is_deterministic` |
| 35 | plan-only writes nothing | `test_plan_only_writes_nothing_and_reports_resume_decision`, `test_plan_only_before_settlement_marks_not_capturable` |
| 36 | `--limit` marked limited | `test_limit_produces_explicit_limited_plan_never_full_coverage` |
| 37, 38 | interruption, 120 symbols / batch 25 | `test_interrupted_run_resumes_from_archive_truth_with_same_plan` |
| 39-41 | old scheduler unchanged, broad scheduler, quoting | `test_fixed_list_schedule_is_byte_identical_to_master`, `test_broad_schedule_is_opt_in_angel_only_and_quotes_spaces`, `test_broad_schedule_cli`, `test_installer_keeps_fixed_mode_default_and_gates_broad_mode`, `test_run_script_broad_mode_needs_no_symbols_file_and_preserves_exit_code` |
| 42 | no secrets in plan/receipt/log | `test_ops_log_and_output_contain_no_secrets` (scans the whole archive tree) |
| 43-45 | capture_runner / 3-symbol / capture_status unchanged | `test_existing_capture_and_archive_modules_unchanged_from_master`, `test_existing_fixed_list_capture_and_broad_capture_share_one_archive`, existing `tests/test_capture_operations.py`, `tests/test_daily_bar_capture.py` |
| 46-52 | membership, corporate actions, sector PIT, Technical V2, Forecast, Valuation, Decision/Discovery unchanged | `test_protected_production_code_unchanged_from_master` + existing suites |
| extra | 2,000-symbol scale, pacing, status, policy guards | `test_two_thousand_symbol_plan_and_resume_scale`, `test_pacing_is_serial_and_bounded`, `test_default_limits_are_conservative`, `test_status_*`, `test_broad_modules_have_no_trading_builtin_hash_or_direct_record_writes` |

## Validation (exact counts)

All runs used `~/si-venv/bin/python` (Python 3.12) from the repository root.

Clock-ordering hotfix (branch based on `7207476`):

| Command / suite | Result |
|---|---|
| `pytest tests/test_broad_universe_capture.py` | 98 passed (85 from PR #7 + 13 new clock-ordering tests) |
| universe: `test_dynamic_universe` + `test_symbol_universe` + `test_universe_selection` / `test_angel_instrument_master` | 81 / 3 passed |
| capture: `test_daily_bar_capture` / `test_capture_operations` | 93 / 60 passed |
| `pytest -q -p no:cacheprovider` (full) | **2162 passed**, 6 warnings (pre-existing). PR #7 merge gave 2149, so the difference is the 13 new tests. |
| new tests run against the pre-fix runner | 7 failed (STALE_OR_FUTURE on the simulated download); all pass with the fix |
| `python -m compileall app -q`, `git diff --check`, pyflakes on changed files | clean |

PR #7 (based on `3fa9da4`):

| Command / suite | Result |
|---|---|
| `pytest tests/test_broad_universe_capture.py` (new) | 85 passed |
| capture: `test_daily_bar_capture` / `test_capture_operations` | 93 / 60 passed |
| archive: `test_historical_archive` | 55 passed |
| backtesting: `test_backtesting_replay` / `test_backtesting_evaluation` | 41 / 28 passed |
| membership: `test_historical_membership` | 92 passed |
| corporate actions: `test_corporate_action_reconciliation` | 66 passed |
| sector PIT: `test_historical_sector_pit` | 60 passed |
| universe: `test_dynamic_universe` / `test_universe_selection` / `test_angel_instrument_master` / `test_symbol_universe` | 53 / 23 / 3 / 5 passed |
| discovery (7 files) | 42 passed |
| Technical V2 (5 files) | 78 passed |
| Forecast (`engine` / `integration` / `math`) | 50 / 68 / 22 passed |
| Valuation (`valuation` / `integration` / `provenance`) | 91 / 19 / 21 passed |
| Fundamentals (`engine` / `evidence` / `metrics` / `normalizer` / `provider` / `catalyst_v14` / NSE provider) | 3 / 7 / 10 / 8 / 11 / 3 / 5 passed |
| Decision (`decision_engine` / `decision_precision`) | 19 / 54 passed |
| `pytest -q -p no:cacheprovider` (full) | **2149 passed**, 6 warnings (pre-existing). `master` @ `3fa9da4` gives 2064 passed, so the difference is the 85 new tests. |
| `python -m compileall app -q` | exit 0 |
| `git diff --check` | clean (new files also checked for trailing whitespace) |
| pyflakes 3.4.0 on the changed Python files | clean (system Python, because `~/si-venv` has no pyflakes) |
| `pwsh` parse of all `scripts/windows/*.ps1` | ok |

## Policy matrix

```
Broad capture uses second archive: NO
Current universe treated as historical membership: NO
Yahoo operationalized as production broad provider: NO
Capture continues after verified window expires: NO
Checkpoint can override archive truth: NO
Infinite retry possible: NO
Multiple archive writers allowed: NO
Current 3-symbol capture behavior broken: NO
Production scoring/weights changed: NO
Live trading added: NO
```
