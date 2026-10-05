# VERIFIED DAILY BAR CAPTURE V1

## Summary

This milestone starts collecting genuinely point-in-time daily bars **from now on**. After each completed NSE
session, a capture job fetches that session's daily candle, checks it, and adds it to the existing
historical archive (`ArchiveStore`) as a `VERIFIED_POINT_IN_TIME` vintage. Its clocks are this system's own
acquisition clocks: `observed_at` is when the fetch finished and `available_at` is when verification finished.

Nothing downloaded today about an older session is promoted. A candle can only be captured during the
window between its session's verified close (+ settlement delay) and the next session's open. Older sessions
are refused (`SESSION_NOT_LATEST_COMPLETED`) and stay `CURRENT_ONLY_UNVERIFIED` through the existing
`bars_from_current_download` path.

Real validation (2026-10-06 01:44 IST, session 2026-10-05, market closed): **0 bars archived.** Yahoo still
returned the 2026-10-05 row with no close about 10 hours after the close, so all 4 symbols were rejected with
`INCOMPLETE_OHLC`. Angel One had no credentials (`PROVIDER_AUTH_UNAVAILABLE`). The archive holds no
verified real bars yet. Details are under "Real validation".

## Architecture

```
CompletedDailyBarProvider.fetch()          (adapter: raw daily rows + our fetch_started_at / fetched_at)
  -> resolve_session()                     (verified calendar, market_clock, technical_v2 session_bounds)
  -> session_row()                         (exactly one midnight-IST row for the expected session)
  -> clock window + corroboration checks   (optional verifying providers, fail-closed on disagreement)
  -> HistoricalBarVersion(VERIFIED_POINT_IN_TIME, observed_at, available_at)
  -> existing identity/duplicate/conflict check against stored vintages
  -> MarketArchive.ingest -> existing validate_bar / find_conflict -> ArchiveStore (append-only JSONL)
  -> CaptureRunReceipt (separate, checksummed, immutable)
  -> MarketArchive.to_bar_archive -> VintagedBarArchive -> FeatureArchive / strict replay (unchanged)
```

New files:

| File | Purpose |
|---|---|
| `app/historical_data/daily_bar_capture.py` | Provider contract, Yahoo/Angel adapter, session resolution, capture orchestration, receipts |
| `app/historical_data/capture_runner.py` | CLI/job boundary (`python -m app.historical_data.capture_runner`) |
| `tests/test_daily_bar_capture.py` | 93 tests (all 34 required categories, settlement-delay policy, extra edge cases) |
| `validate_daily_bar_capture.py` | Small real validation script |
| `daily_bar_capture_real_validation.json` | Output of the real validation |
| `VERIFIED_DAILY_BAR_CAPTURE_V1_REPORT.md` | This report |

Modified: `.gitignore` (adds the local `storage/historical_archive/` capture data directory).
No existing module was changed. `models.py`, `validation.py`, `ingestion.py`, `store.py`,
`market_archive.py`, `manifests.py`, `app/data`, `app/backtesting`, `app/technical_v2` and all policy
packages are byte-identical to `b281837` (tests check this).

## Provider interface

```python
class CompletedDailyBarProvider(Protocol):
    name: str
    def preflight(self) -> None: ...          # raise CaptureUnavailable(reason, systemic=True) on auth/config failure
    def fetch(self, symbol, exchange, session_date, clock) -> ProviderObservation: ...
```

`ProviderObservation` is immutable and holds: provider, symbol, provider symbol, instrument identity, raw
daily rows (`raw_timestamp`, OHLCV), `fetch_started_at`, `fetched_at`, optional provider data version, and a
whitelisted provenance JSON. Adapters raise `CaptureUnavailable(reason_code)`; exception text is never stored.

`MarketDataProviderAdapter` wraps any existing `MarketDataProvider` (Yahoo, Angel One) with no changes to the
providers:

- Requires `timestamp_convention("1d") == "SESSION_DATE"`; anything else blocks the batch
  (`PROVIDER_TIMESTAMP_CONVENTION_UNKNOWN`).
- Calls the provider's existing `_ensure_authenticated()` during preflight when it has one (Angel One).
  Failure blocks the batch when the provider is primary (`PROVIDER_AUTH_UNAVAILABLE`), or is recorded in
  `provider_failures` when it is only a verifier.
- Stocks map through the existing `build_ticker` (`RELIANCE` -> `RELIANCE.NS`).
- Benchmarks are captured only for explicitly mapped index tickers (default `^NSEI`). An unmapped index
  returns `INSTRUMENT_MAPPING_UNAVAILABLE`; nothing is guessed. `^NSEI` works on Yahoo directly and on Angel
  One through its existing static index mapping (`Nifty 50`, token `99926000`).
- Fetches `period="5d", interval="1d"` and passes rows through without filling or repairing values.

## Clock semantics

| Field | Value |
|---|---|
| `event_time` | Session date (midnight, `SESSION_DATE` convention) |
| `fetch_started_at` | Our clock just before the provider call (receipt and provenance) |
| `observed_at` | Our clock when the primary provider response arrived |
| `available_at` | Our clock after the row, clock-window and corroboration checks passed (>= `observed_at`) |
| `ingested_at` | Set by existing ingestion (excluded from content identity) |

`observed_at`/`available_at` are never set to the exchange close or the event date. Providers expose no
stricter defensible availability timestamp, so V1 uses only acquisition clocks. A capture is rejected
(`CAPTURE_CLOCK_INVALID`) unless:

```
session_close + settlement_delay <= fetch_started_at <= observed_at <= available_at < next_session_open
```

The settlement delay is a trust-policy minimum, `MIN_VERIFIED_SETTLEMENT_DELAY = 60 minutes`. It can only be raised:
`DailyBarCapture` and `resolve_session` raise `ValueError` for any delay that is not a `timedelta` >= 60 minutes,
and the CLI's `--settlement-minutes` rejects zero, negative, NaN, infinite or < 60 values with an argparse error
(exit 2). Both checks run before any provider is built or called and before anything is written. Special
sessions use their own close plus the same minimum (e.g. 19:15 close -> capture from 20:15). There is no
test-only bypass: tests keep the 60 minute minimum and control timing with injected clocks.

```
Minimum verified settlement delay weakened by runtime config: NO
Invalid delay can call provider: NO
Invalid delay can write archive: NO
Special session uses same minimum delay policy: YES
```

## Session-completion and calendar rules

All session logic reuses existing code: `calendar_service.get_calendar` (verified JSON cache),
`market_clock.get_expected_trading_date`, `calendar_service.get_next_trading_day`, and
`technical_v2.bars.session_bounds` for open/close (special sessions use their own times; 15:30 is never
assumed for them).

The job blocks the whole batch, makes no provider call and archives nothing when:

| Condition | Reason |
|---|---|
| No calendar for the current, session or next-session year | `CALENDAR_UNAVAILABLE` |
| Calendar not `VERIFIED`, malformed, or `verified_at` missing/in the future | `CALENDAR_UNVERIFIED` |
| Special session with no open/close time (today's or the next session) | `SPECIAL_SESSION_TIMING_UNRESOLVED` |
| Requested date is a holiday/weekend | `NON_TRADING_DAY` |
| Session still open or within the settlement delay | `SESSION_NOT_COMPLETED` |
| Requested date is older than the latest completed session | `SESSION_NOT_LATEST_COMPLETED` |
| Next session has already opened | `CAPTURE_WINDOW_EXPIRED_NEXT_SESSION_OPENED` |
| Archive corruption detected for a requested symbol | `ARCHIVE_CORRUPTION_DETECTED` |

Default mode resolves the latest completed session itself. Between close and close + delay it reports
`SESSION_NOT_COMPLETED` and does not fall back to the previous session. On a holiday it captures the previous
trading session (still inside that session's window), never a holiday-dated bar.

Note: the current 2026 calendar has the 2026-11-08 Muhurat session with no times, so capture on 2026-11-06
(Friday, next session unresolved) and 2026-11-08 fails closed until the calendar is updated. The calendar only
covers 2026, so capture also fails closed from 2027-01-01 until a verified 2027 calendar is added.

Per-row checks (per symbol, rejected not repaired):

| Condition | Outcome / reason |
|---|---|
| Provider returned no rows | `UNAVAILABLE` / `NO_COMPLETED_SESSION_ROW` |
| Latest row older than the expected session | `REJECTED` / `STALE_PROVIDER_RESPONSE` |
| Any row after the expected session | `REJECTED` / `PROVIDER_ROW_AFTER_EXPECTED_SESSION` |
| Unparseable or non-midnight daily timestamp | `REJECTED` / `AMBIGUOUS_DAILY_TIMESTAMP` |
| Several different rows for the session | `REJECTED` / `AMBIGUOUS_DUPLICATE_SESSION_ROWS` |
| Missing/NaN open, high, low or close | `REJECTED` / `INCOMPLETE_OHLC` |
| Impossible OHLC or negative volume (existing `impossible_ohlc`) | `REJECTED` / `IMPOSSIBLE_OHLC` |

Volume may be missing (indices); it is stored as `None`.

## Multi-provider verification and conflicts

The first provider is primary: its observation is the one archived (`source`, `version`, `price_basis` use
its name). Additional `--verify-provider`s are corroborating observations.

- Any verifier whose open/high/low/close differs from the primary by more than `PRICE_TOLERANCE = 0.01`
  (absolute, rounding/formatting only) -> `CONFLICT` / `PROVIDER_DISAGREEMENT`. Nothing is archived; each
  provider's observation is kept in the receipt's `observations_json`. Prices are never averaged and no
  provider is silently chosen.
- Volume differences are recorded as warnings only.
- An unavailable verifier is recorded (`CORROBORATION_UNAVAILABLE:<name>` warning, `provider_failures`).
  With `--require-corroboration`, a capture without at least one agreeing verifier is `UNAVAILABLE`.
- A failed primary is `UNAVAILABLE` and never falls back to a verifier or to unverified historical data.

## Idempotency and vintages

Vintage identity: `capture:<PROVIDER>:<session>:r<revision>` (revision defaults to 1, set explicitly with
`--revision`).

| Situation | Outcome |
|---|---|
| First capture for symbol + session + provider | `ARCHIVED` |
| Same identity, identical OHLCV | `DUPLICATE` (no write) |
| Same identity, different OHLCV | `CONFLICT` / `SAME_VERSION_DIFFERENT_VALUES` (no write) |
| New explicit revision, different OHLCV | `ARCHIVED` as a new vintage with a later `available_at` |
| New explicit revision, same values as the latest stored vintage | `DUPLICATE` |

Records are never overwritten. Existing ingestion still runs `validate_bar` and `find_conflict`, so the
archive's own guarantees apply on top. Replay picks the latest eligible vintage at T, so an earlier replay
does not change when a revision is added (tested).

## Storage and receipts

Archive records go to the existing `ArchiveStore` (`<root>/records/bar_version/<SYMBOL>.jsonl`), with the
existing manifest per ingestion batch. Default root: `storage/historical_archive` (now git-ignored).

Each run also writes an immutable receipt to `<root>/capture_runs/<session>_<run_id>.json`:
`{"receipt_hash": sha256(receipt), "receipt": ...}`. `load_receipt` re-hashes it and raises on tampering.
Receipt fields: run ID, exchange, session date and close, start/end times, requested symbols (sorted),
primary/verifying providers, status (`COMPLETED`/`PARTIAL`/`BLOCKED`), systemic reasons, provider failures,
counts per outcome, conflicts, calendar identity (source, `verified_at`, SHA-256 per year), code identity
(git commit + app source hash), settlement delay, tolerance, archive manifest ID, and per-symbol results.

Per-symbol results contain the fields requested in the brief: run ID, exchange, session date, symbol,
provider, provider symbol, instrument identity, interval, expected close, `fetch_started_at`, `observed_at`,
`available_at`, event time, OHLCV, provider raw timestamp, verification status/basis, version, record hash,
outcome, reason code, calendar hash, provider data version, per-provider observations and warnings.

Receipts and records contain reason codes only. Provider exception messages, environment variables and
tokens are never written (tested with a provider that puts a token in its error message).

Failures are isolated per symbol (an unexpected exception becomes `REJECTED` /
`CAPTURE_INTERNAL_ERROR:<ExceptionType>`). Systemic failures (calendar, primary auth, corruption) block the
batch; a primary outage on every symbol of a multi-symbol batch adds `PROVIDER_WIDE_FAILURE`.

## Real validation

Run: `python validate_daily_bar_capture.py` at 2026-10-05 20:14:17 UTC = **2026-10-06 01:44 IST**.
Market session at that time: `CLOSED`. Resolved session: **2026-10-05** (close 15:30 IST), inside its capture
window. Primary provider: Yahoo. Verifier: Angel One. Symbols: RELIANCE, TCS, INFY, ^NSEI.

| Run | Status | Archived | Duplicate | Rejected | Unavailable | Conflict | Reasons |
|---|---|---|---|---|---|---|---|
| First run `cap-9894f4278f1ea623` | PARTIAL | 0 | 0 | 4 | 0 | 0 | all `INCOMPLETE_OHLC` |
| Rerun `cap-161d42c44bedb2b3` | PARTIAL | 0 | 0 | 4 | 0 | 0 | all `INCOMPLETE_OHLC` |
| Old session 2026-10-01 `cap-71c815d1f512d2b9` | BLOCKED | 0 | 0 | 4 | 0 | 0 | `SESSION_NOT_LATEST_COMPLETED` |

- Yahoo's row for 2026-10-05 had open, high, low and volume but **`Close` = NaN** for all four symbols
  (confirmed with a direct `yf.download`). The capture rejected it rather than filling it. Fetch times:
  20:14:17.68–20:14:18.07 UTC. Because nothing passed, no `observed_at`/`available_at` was assigned and no
  candle event timestamp was archived.
- Angel One preflight: `PROVIDER_AUTH_UNAVAILABLE` (no credentials on this machine; none were requested).
- The rerun could not demonstrate `DUPLICATE` on real data because nothing was archived; duplicate behaviour
  is covered by tests.
- Requesting the older 2026-10-01 session was refused, so today's download of it was not promoted.
- Archive after validation: 0 bar records, 0 manifests, 3 receipts. `store.verify()` passed.

Conclusion: the system correctly refused to create verified history from an incomplete provider row. It has
**not** yet archived any real verified bar. A real archive starts on the first evening when the provider
returns a complete row inside the window (or once Angel One credentials are configured on the job host).

## Tests

`tests/test_daily_bar_capture.py`: 93 passed. Coverage of the 34 required categories:

| # | Category | Test(s) |
|---|---|---|
| 1 | Completed trading day archives | `test_completed_trading_day_capture_archives_verified_vintage` |
| 2 | Session still open rejected | `test_open_or_unsettled_session_rejected`, `test_settled_session_default_mode_never_falls_back_to_expired_previous_session` |
| 3 | Holiday not archived | `test_holiday_session_is_never_archived`, `test_default_mode_on_holiday_captures_previous_session_not_a_holiday_bar` |
| 4 | Missing calendar fails closed | `test_missing_calendar_fails_closed`, `test_stale_or_unverified_calendar_fails_closed` |
| 5 | Special session times | `test_special_session_uses_special_session_times`, `test_unscheduled_special_session_fails_closed` |
| 6 | Wrong candle date | `test_stale_wrong_date_or_ambiguous_provider_response_rejected` (stale/future) |
| 7 | Incomplete OHLC | `test_incomplete_ohlc_rejected`, `test_adapter_preserves_nan_close_as_incomplete` |
| 8 | Impossible OHLC | `test_impossible_ohlc_rejected` |
| 9 | Stale/ambiguous response | `test_stale_wrong_date_or_ambiguous_provider_response_rejected`, `test_provider_clock_before_settled_close_rejected`, `test_capture_window_closes_when_next_session_opens` |
| 10 | Acquisition time is `observed_at` | `test_acquisition_timestamp_becomes_observed_at_and_available_at_follows_verification` |
| 11 | `available_at` not backdated | `test_available_at_is_never_backdated_to_exchange_close` |
| 12 | Current download not promoted | `test_current_historical_download_is_not_promoted` |
| 13–14 | First run archives / rerun duplicate | `test_first_run_archives_and_exact_rerun_is_duplicate` |
| 15 | Same identity, different OHLC | `test_same_identity_different_ohlc_conflicts_without_overwrite` |
| 16 | Later revision needs explicit identity | `test_later_provider_revision_needs_explicit_identity_and_stays_invisible_earlier` |
| 17–18 | Future vintage invisible / visible after `available_at` | `test_future_vintage_invisible_and_visible_after_available_at` |
| 19 | Provider unavailable, no fake data | `test_primary_unavailable_creates_no_fake_or_fallback_data`, `test_primary_auth_unavailable_blocks_batch`, `test_provider_wide_outage_is_visible` |
| 20 | Disagreement fails closed | `test_provider_disagreement_fails_closed_and_preserves_both_observations` |
| 21 | Deterministic tolerance | `test_rounding_only_tolerance_is_deterministic`, `test_verifier_unavailable_is_warning_unless_corroboration_required` |
| 22 | One symbol failure isolated | `test_one_symbol_failure_does_not_abort_others`, `test_invalid_symbol_isolated` |
| 23 | Systemic calendar failure blocks batch | `test_systemic_calendar_failure_blocks_whole_batch` |
| 24 | Symbol order irrelevant | `test_symbol_order_does_not_affect_output` |
| 25 | Deterministic receipt | `test_receipt_deterministic_except_run_clocks_and_ids`, `test_receipt_tampering_detected` |
| 26 | No secrets | `test_secrets_never_appear_in_receipt_or_archive` |
| 27 | Benchmark adapter | `test_benchmark_capture_uses_explicit_mapping_only`, `test_volume_may_be_unavailable_for_indices`, `test_adapter_requires_session_date_convention_and_auth` |
| 28 | Archive checksum valid | `test_archive_checksum_valid_and_corruption_blocks_capture` |
| 29 | Replay consumes captured vintage | `test_replay_consumes_captured_verified_vintages` |
| 30–34 | Technical V2 / Decision / Discovery / Forecast / Valuation unchanged | byte-identity tests against `b281837`, plus `test_data_providers_backtesting_and_archive_core_unchanged` |
| – | Settlement-delay minimum | `test_delay_below_policy_minimum_fails_before_provider_call_or_write`, `test_resolve_session_rejects_weakened_delay`, `test_default_delay_is_policy_minimum`, `test_exactly_sixty_minutes_after_close_is_allowed`, `test_larger_conservative_delay_is_allowed`, `test_special_session_uses_special_close_plus_same_minimum`, `test_verified_vintage_cannot_be_produced_before_regular_close_plus_minimum`, `test_every_archived_vintage_starts_fetch_at_or_after_close_plus_minimum`, `test_cli_cannot_weaken_delay_and_fails_before_provider_or_archive`, `test_cli_accepts_minimum_and_conservative_delay` |
| – | CLI job boundary | `test_cli_job_decides_eligibility_and_writes_receipt`, `test_cli_unknown_provider_blocks_without_fallback` |

Validation commands:

| Command | Result |
|---|---|
| `pytest tests/test_daily_bar_capture.py -q` | 93 passed |
| `pytest tests/test_historical_archive.py -q` | 55 passed |
| `pytest tests/test_backtesting_replay.py tests/test_backtesting_evaluation.py -q` | 69 passed |
| `pytest tests/test_forecast*.py -q` | 140 passed |
| `pytest tests/test_valuation*.py -q` | 131 passed |
| `pytest tests/test_discovery*.py -q` | 42 passed |
| `pytest tests/test_technical_v2*.py -q` | 78 passed |
| `pytest tests/test_fundamental*.py -q` | 42 passed |
| `pytest -q` | 1786 passed, 6 pre-existing warnings (was 1693) |
| `python -m compileall app -q` | exit 0 |
| `git diff --check` | clean |
| pyflakes (new files) | clean |

## How to run the daily job

```bash
python -m app.historical_data.capture_runner --symbols RELIANCE,TCS,INFY --benchmarks ^NSEI
# options: --provider ANGEL_ONE  --verify-provider YAHOO  --require-corroboration
#          --symbols-file symbols.txt  --archive-root storage/historical_archive
#          --settlement-minutes 90 (only >= 60 allowed)  --revision 2 (explicit new provider vintage)
```

Schedule it once or more each evening after the close, e.g. 17:30 and 21:00 IST (Windows Task Scheduler or
cron). Running it at any time is safe: the job decides whether a session is capturable. A second run is
idempotent and retries symbols the provider had not finalised yet. Exit codes: `0` completed, `1` partial,
`2` blocked. Credentials come only from the existing provider configuration (`ANGEL_*` environment variables);
no scheduler or GitHub workflow is added.

## What becomes `VERIFIED_POINT_IN_TIME`

Only a daily row for the latest completed session, fetched by this job after the verified close + settlement
delay and before the next open, with a single unambiguous midnight-dated row, complete and possible OHLC, no
provider disagreement, a valid clock window, and acceptance by existing archive ingestion.

## What remains `CURRENT_ONLY_UNVERIFIED`

Every bar for a session this job did not observe inside its window: historical downloads, backfills, missed
days, and any row fetched after the next session opened. These enter only through
`bars_from_current_download` and remain unusable for strict replay.

## Limitations

- **No real verified bar archived yet** (Yahoo row incomplete at validation time; Angel One not configured).
- Yahoo is development/research grade; its daily close can stay empty for hours after the close.
- Provider rows carry no provider availability clock, so `available_at` is our verification clock.
- Prices are stored as published by the primary provider (`<PROVIDER>_DAILY_AS_PUBLISHED`); later corporate
  action adjustments are not reconciled (`comparable_prices_verified = False`).
- A missed evening cannot be recovered as verified history.
- The 2026-11-08 Muhurat session has no times in the calendar, and there is no 2027 calendar, so capture fails
  closed on those dates until the calendar is updated.
- Single-writer store; no lock if two jobs run at the same moment.
- Historical universe membership and sector history are still unavailable, so strict replay still needs
  verified membership snapshots.
- Not scheduled anywhere yet; the job must be put on a host with network access (and Angel One credentials
  if Angel One is the primary).

## Next step after enough history accumulates

Once the archive holds enough consecutive verified sessions for the replay warm-up (Technical V2 needs roughly
a year of daily bars for its longest indicators), build the strict-replay feature bundle straight from the
capture archive (`MarketArchive.to_bar_archive` -> `feature_bundle`), add verified point-in-time universe
snapshots captured the same way, and start true walk-forward evaluation and forecast calibration on sessions
whose labels have closed.
