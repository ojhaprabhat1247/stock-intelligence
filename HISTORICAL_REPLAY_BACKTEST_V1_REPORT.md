# Historical Replay + Backtest / Evaluation Harness V1

Baseline: `d70338c Add forecast probability engine V1`. Work began from a clean
working tree. This implementation adds a research harness; no existing production
module, weight, threshold, probability transform, or execution policy was edited.
No commit or push was made.

## Architecture and files

New package `app/backtesting/`:

| File | Responsibility |
|---|---|
| `__init__.py` | Public replay contracts |
| `models.py` | Immutable requests, contexts, snapshots, outcomes, error records, splits |
| `policy.py` | Versioned evaluation-only horizons, class thresholds, bins, top-K |
| `archives.py` | Immutable bar cache, universe checks, as-of selection, archived filings |
| `replay.py` | Existing Technical, Fundamentals, Decision, Valuation, Forecast and Discovery calls |
| `labels.py` | Separate future-price capability and forward outcomes |
| `evaluator.py` | Frozen-prediction joins, ranking, missed winners, false positives |
| `metrics.py` | Forecast, discovery, decision-state and stratified metrics |
| `storage.py` | Append-only checksummed snapshots, JSONL outputs, compressed caches |
| `runner.py` | Serial orchestration, manifests, phase isolation, resume, offline CLI |
| `reports.py` | Per-run Markdown audit |

Also created `tests/test_backtesting_replay.py`,
`tests/test_backtesting_evaluation.py`, `validate_historical_replay.py`, this report,
and the validation artifacts described below. Existing files modified: **none**.

The actual live runner, provider router and V2 data builder were inspected. The
live V2 builder uses current routing, quotes and `mode=LIVE`; the new harness does
not call that acquisition path for historical events. It calls the existing V2
record adapter with prefiltered strict-replay bars. It does not create a current
FundamentalService, request today's universe, fetch news, or execute orders.

## Exact point-in-time contract

An event is a normalized symbol and an explicit timezone-aware evaluation time T.

1. The archive must attest `VERIFIED_ARCHIVED_VERSIONS`. Current downloads cannot
   acquire that status merely by receiving an old timestamp.
2. Only rows with timezone-aware `observed_at <= available_at <= T` and a completed
   candle (`bar_close_at <= T`) enter a prepared context. Availability must also
   follow candle completion. Technical V2's unchanged `STRICT_REPLAY` eligibility
   validates provider convention, session bounds, core OHLC and duplicates.
3. For multiple versions of one candle, the latest eligible revision wins.
   Conflicting equal-version values fail closed. Input ordering is immaterial.
4. Daily bars require `SESSION_DATE`; intraday bars require V2's explicit START or
   END semantics. Intraday forecast label evaluation is unavailable in V1.
5. Calendars must be verified/fetched by T. Their content is frozen in context
   provenance and hashed. A changed calendar between preparation and replay is
   rejected. The repository has one current calendar, not an archive of historical
   revisions; dates predating its verification need an earlier archived calendar.
6. Only the filtered context reaches model calls. Current fundamentals and
   classifications cannot be supplied through a prebuilt scan record.

An absent benchmark reduces available evidence; an invalid stock history prevents
that symbol/date's snapshot. Causal support/resistance, pivots and lifecycle rules
remain the existing Technical V2 implementation.

Archive attestations are caller/source contracts, not cryptographic certification
of vendor truth. Reliable real replay requires actual retained historical versions.

## Feature / label boundary and immutable snapshots

`prepare_context` has archive access and emits a frozen `ReplayContext` whose data
is canonical JSON. `replay(context)` receives no outcome store, download callback,
current service, or forward-price argument. It defensively rechecks eligible rows.

`ReplaySnapshot` contains canonical immutable JSON with a SHA-256 content identity.
Reading `payload()` returns a new object. Recursive validation rejects outcome and
secret fields; Forecast V1's static `SIMPLE_CLOSE_TO_CLOSE_RETURN` evaluation-contract
descriptor is retained. No observed outcome is included in model evidence.

The runner finishes and persists every successful prediction before invoking any
outcome-store `load`. `build_labels` requires a frozen snapshot. Labels and evaluator
records refer to its checksum and cannot mutate it. Tests replace future prices
and future revisions while proving prediction snapshots remain identical; spies
also verify the actual Decision and Forecast input objects contain only features.

Snapshots include run/symbol/time/mode, selected source versions and hashes, market
endpoints and counts, financial period/revision IDs, Technical, Decision, trade plan,
Discovery lanes, Valuation, Forecast, risk, classifications, warnings, unavailable
reasons, phase failures, sizing-input fingerprint, and engine/policy/schema versions.
The large V2 lifecycle checkpoint and arbitrary provider fields are excluded.
Exact prepared contexts are retained separately for offline reproduction.

## Universe and sector safety

| Mode | Contract | Survivorship statement |
|---|---|---|
| EXPLICIT_SYMBOL_LIST | Nonempty researcher-supplied symbols; normalized/deduplicated | NOT_SURVIVORSHIP_FREE |
| VERIFIED_POINT_IN_TIME_UNIVERSE | Exactly one verified membership snapshot valid and available at T; requested membership must match | Delisting coverage explicitly declared; no claim made by the validation runs |
| CURRENT_UNIVERSE_RESEARCH_ASSUMPTION | Explicit symbols plus explicit opt-in | NOT_SURVIVORSHIP_FREE |

Missing, expired, future or ambiguous required membership fails in the UNIVERSE
phase. The harness never implicitly loads the dynamic Angel universe.
Each snapshot exposes universe mode/source, membership_as_of and survivorship status;
the manifest records this for the full schedule.

Sector evidence needs a source/version, explicit historical attestation, a valid
effective interval and `observed_at <= available_at <= T`. Current configured sector
maps have no such attestation and become UNKNOWN. With genuine archived classification
and benchmark bars, Technical/Decision/Discovery may use sector RS. Rotation is not
reconstructed. Forecast's existing historical SECTOR_RS exclusion remains active.

## Historical fundamentals and valuation

Only `FundamentalHistory` periods are accepted, never today's `FundamentalAnalysis`.
Each admitted filing revision requires a revision ID, explicit archived-version
attestation, observation/availability clocks, publication provenance, period dates,
currency and reporting basis. Future disclosures and revisions are removed before
selecting the latest eligible revision of each period. Equal-version conflicts fail
that optional channel. Existing eligible-history rules enforce contiguous periods,
compatible reporting bases and staleness limits.

The unchanged Fundamental Engine rebuilds analysis from those selected periods.
Decision and the replay-specific Discovery input adapter can consume this proven
historical analysis with unchanged scoring rules. Without archived versions, the
channel is UNAVAILABLE. A current filing's period-end date is never used as its
publication/observation clock. Revision-history completeness is not inferred.

Valuation uses its existing `HISTORICAL_REPLAY` path and remains unavailable.
Historical price/current EPS is never computed. Forecast retains its V1 historical
business, sector and valuation exclusions, so its long horizon can remain unavailable
even when a separately reconstructed historical business analysis exists.

News/catalyst archives are not implemented in this milestone; these channels remain
unavailable. This limitation is explicit in snapshots and manifests.

## Versioned forward-label policy

Policy: `forward-label-research-v1.0`. These are evaluation research definitions,
not fitted thresholds or a change to Forecast's prior.

| Horizon | Completed future trading sessions | UPSIDE | DOWNSIDE |
|---|---:|---:|---:|
| Short | 20 | return >= +5% | return <= -5% |
| Medium | 63 | return >= +10% | return <= -10% |
| Long | 252 | return >= +20% | return <= -20% |

Returns between the two thresholds are NEUTRAL. Session counts match Forecast V1's
evaluation-session contracts. Missing sessions are not compressed into a shorter
calendar history; insufficient maturity or a gap yields an unavailable label.

Reference: the frozen latest completed close at T. Future label prices must have a
verified comparable basis matching that reference. A revised/missing anchor or
unverified adjustment basis fails closed. These are price returns, not dividend
total returns. Label availability is recorded for subsequent split purging.

- Forward return: final close / frozen close - 1.
- Benchmark return: benchmark close at the same horizon endpoint / frozen benchmark close - 1.
- Excess return: stock return minus benchmark return.
- MFE: max(0, maximum future High / frozen close - 1).
- MAE: min(0, minimum future Low / frozen close - 1).
- Maximum drawdown: most negative close/running-close-peak - 1, including the initial close.
- Hit/winner: UPSIDE and nonnegative benchmark excess. Missing benchmark means the
  hit is unavailable, even if the stock's realized class is known.
- Time to threshold: first future session whose **close** crosses the upside
  threshold; intraday high touches are not treated as completed close crossings.

## Metrics and error analysis

Forecast metrics are computed separately per horizon:

- Directional accuracy compares upside-vs-downside probability on realized
  directional classes; neutral outcomes are excluded and that denominator is shown.
- Three-class argmax accuracy and actual-by-predicted confusion matrix.
- Multiclass Brier score sums squared errors over three classes, then averages observations.
- Log loss uses natural logs and a versioned 1e-15 floor for zero probabilities.
- Ten equal-width calibration buckets for each class and for the top label;
  sample-weighted top-label ECE and classwise ECE.
- Sharpness as mean maximum probability; entropy in nats.
- Coverage/confidence strata: [0,25], (25,50], (50,75], (75,100].

Metrics compare to the fixed research class definitions above, not an empirical
validation of Forecast's volatility bands. Status stays HEURISTIC_PRIOR. Empty
denominators are null, never reported as zero accuracy.

Discovery ranks ALL successful same-time snapshots by score descending, coverage
descending, symbol ascending before label filtering. An unlabelled top-ranked symbol
keeps its place. Results include candidate precision, retained-winner recall,
missed-winner rate, winner rank percentiles, top-1/5/10 recall, retained outcome counts
and return summary, first scheduled detection, and lead time to the first observed
upside close crossing. Lead time can be negative; it is not claimed to establish
breakout causality. Failed replay events and missing labels have separate coverage
accounting; a ranking over successful replays is not silently the complete universe.

A **missed winner** has an available winner label and either was not retained or
ranked below the versioned research cutoff (top 10 by default). Records contain only
T-time evidence in `evidence_at_t_json`; future returns live in `outcome_json`.

A **false positive** was retained or had upside probability >= 0.5, then realized
DOWNSIDE. Records preserve original evidence/confidence/coverage, realized returns,
MAE/MFE and whether risk vetoed at T. `risk_gate_saved_system` is explicitly NOT
ESTABLISHED and future entry validity is NOT EVALUATED because there is no fill
simulator. The reported false-positive rate uses all labelled downside events as
its denominator. This avoids treating every neutral retained candidate as a failure.

Decision-state tables show sample/label counts, realized classes, mean forward
returns and BUY_READY + VALID-plan eligibility. WATCH is not automatically an error.
No fees, slippage, gap fills, same-bar stop/target priority or strategy P&L is invented.

## Time splits and walk-forward preparation

`EvaluationWindow` records prediction start/end and the latest associated label
maturity. `TimeSplit` requires train_end < validation_start, validation_end <
test_start, and explicit label-maturity purges before the next split. Overlapping
prediction or label windows fail. No random shuffling exists.

`WalkForwardFold` freezes policy before validation and enforces increasing fold
indices, expanding/advancing training endpoints, nonoverlapping forward test periods
and nondecreasing policy-freeze times. The contracts do not tune or fit anything.
Callers must derive label maturity from actual available outcomes, not optimistic
calendar-day approximations.

## Storage, performance and failure handling

Each run has separate `manifest.json`, `replay_snapshots.jsonl`,
`forward_labels.jsonl`, `evaluation_records.jsonl`, `aggregate_metrics.json`,
`missed_winners.jsonl`, `false_positives.jsonl`, `failures.jsonl` and `report.md`.
JSONL records serialize immutable nested payloads as canonical JSON strings.
Gzip caches store only named OHLCV/clock fields; gzip contexts store exact eligible
inputs. Files are content-addressed. Reads check content identities.

The manifest records UTC creation time, Git commit, a hash of actual app source
(including uncommitted code), request/schedule, symbols, all policy versions, source
hashes, calendar hashes, membership assumptions, survivorship/revision limitations,
label observation time and counts. Snapshots append; evaluator artifacts replace
atomically. Snapshot mutation or a changed code/data/policy/calendar configuration
is rejected on resume. Completed snapshots are reused; failed events are retried.
An interrupted/truncated JSONL entry fails closed rather than being silently ignored.

Processing is serial. One immutable archive per symbol and a shared benchmark avoid
repeated downloads. Real validation can reuse `--bar-cache`. The V1 runner keeps
aggregate evaluation rows in memory: storage is streamable, but very large runs will
need streaming aggregation, indexed resume and partitioning. No concurrency or speed
optimization weakens as-of checks.

Failures are isolated by symbol/date and phase: UNIVERSE, MARKET_DATA, FUNDAMENTALS,
TECHNICAL, VALUATION, FORECAST, LABEL, EVALUATION, plus DECISION and DISCOVERY.
Optional channel failures preserve otherwise usable snapshots. Expected missing
channels and immature labels are availability reasons, distinct from exceptions.
Raw provider exception text is excluded. No generic failed_count replaces phase totals.

## Validation artifacts and real-provider result

Authoritative final runs are in `storage/backtesting_v1/`. Earlier development and
sandbox-access attempts remain in `storage/backtesting_validation/` as separately
manifested audit records; their code hashes identify those earlier executions.

**Real probe:** explicit RELIANCE, TCS, TATASTEEL, with Nifty as benchmark, at
2026-09-15 16:00 IST and 2026-09-22 16:00 IST. Yahoo daily data was actually downloaded
on 2026-10-05; 251 rows for each stock and 246 for Nifty, spanning 2025-10-06 through
2026-10-05. The sandbox initially blocked Yahoo's cache database; the authorized
outside-sandbox acquisition succeeded. Final validation reused that immutable cache.

All six symbol/date events failed MARKET_DATA eligibility with
`HISTORICAL_BAR_VERSIONS_UNVERIFIED`. Real snapshots: **0**. Real labels: **0**.
All real forecast/discovery metrics are unavailable; missed-winner and false-positive
records are empty because no eligible evaluation exists, not because performance
was perfect. Technical, RS, fundamentals, sector, valuation and forecast outputs
are not asserted for these failed events. Universe is NOT_SURVIVORSHIP_FREE.
Current vendor history cannot prove earlier observations, adjustment vintages or
archived revisions. No clocks were backdated to force a result.

**Synthetic mechanics run:** explicitly generated SYNTH_UP, SYNTH_DOWN and
SYNTH_MIXED, with a generated benchmark and a declared fictional weekday calendar,
at 2026-04-01 and 2026-06-01 16:00 IST. Observation cutoff: 2026-10-01 16:00 IST.
This is not real historical performance. It produced **6 snapshots, 18 labels,
12 available labels, 6 immature long labels, 0 failures, 0 missed-winner records
and 0 false-positive records**. Dedicated adversarial tests exercise misses and
false positives rather than relying on this friendly demonstration.

| Synthetic horizon | Forecast samples | Brier | Log loss | ECE | Labelled winners | Retained winner recall |
|---|---:|---:|---:|---:|---:|---:|
| Short | 6 | 0.5048101455 | 0.8662035159 | 0.0788512175 | 2 | 1.0 |
| Medium | 6 | 0.5057396555 | 0.8723308163 | 0.0716296151 | 2 | 1.0 |
| Long | 0 | unavailable | unavailable | unavailable | 0 | unavailable |

These numbers validate plumbing only. They establish no predictive accuracy,
survivorship-free result, trading profitability or calibration.

## Running the harness

Offline API: create `BarArchive` objects with genuine provenance, assemble
`FeatureArchive`, `ReplayRequest`, and a separate `OutcomeStore`, then call
`run_backtest(..., output_root=..., labels_as_of=...)`. Use `resume=True` only for
the identical configuration. `load_context` and `replay` reproduce a saved context
under the matching recorded calendar. `load_bar_archive` checks and restores a cache.

Offline CLI:

```text
python -m app.backtesting.runner --request request.json --features features.json --outcomes outcomes.json --labels-as-of 2026-10-05T18:00:00+00:00 --output-root storage/my_replay
```

Request JSON maps to `ReplayRequest`. Feature JSON contains `bars` (serialized
`BarArchive` objects) and optional `fundamentals`/`sectors`; outcome JSON contains
its separate `bars`. The CLI does not acquire providers. For small demonstrations:

```text
python validate_historical_replay.py --mode synthetic --output-root storage/new_demo
python validate_historical_replay.py --mode real --output-root storage/new_probe
```

Use a fresh output directory for a new validation run. A real probe is expected to
remain unavailable until a genuine point-in-time archive is supplied.

## Test results

The requested suite order was followed. PowerShell expanded the test-file globs
explicitly and used the repository's `.venv` Python/pytest.

| Check | Result |
|---|---:|
| New backtesting tests | 69 passed (41 replay/contracts, 28 labels/evaluation) |
| `tests/test_forecast*.py` | 140 passed |
| `tests/test_valuation*.py` | 131 passed |
| `tests/test_discovery*.py` | 42 passed |
| `tests/test_technical_v2*.py` | 78 passed |
| `tests/test_fundamental*.py` | 42 passed |
| Relevant Decision/runner tests | 111 passed |
| Full `pytest -q` | **1638 passed in 133.22s (0:02:13)** |
| `python -m compileall app -q` | PASS, exit 0 |
| `git diff --check` | PASS, exit 0 |

The Decision/runner group comprises `test_decision_engine.py`,
`test_decision_precision.py`, `test_trade_decision.py`,
`test_trade_decision_integration.py`, `test_trade_decision_wait_structure.py`,
`test_market_scan_fundamental_integration.py`, `test_market_scan_runner.py`, and
`test_discovery_runner_integration.py`.

The full suite ran with authorized cache access for its existing live Yahoo
benchmark test. No tests failed or were skipped. Protected production modules are
also compared byte-for-byte (normalizing checkout line endings) with d70338c by a
new regression test. Final validation manifests' app-source hashes match the
completed implementation. A separate check found no trailing whitespace in the
15 new source/test/report files, which ordinary `git diff --check` does not inspect
while untracked.

Final `git status --short`:

```text
?? HISTORICAL_REPLAY_BACKTEST_V1_REPORT.md
?? app/backtesting/
?? storage/backtesting_v1/
?? storage/backtesting_validation/
?? tests/test_backtesting_evaluation.py
?? tests/test_backtesting_replay.py
?? validate_historical_replay.py
```

No existing tracked file is modified. No commit or push was performed.

## Next steps, without tuning this dataset

1. Retain immutable, versioned OHLCV observations with actual first-seen and revision
   clocks, point-in-time corporate-action/share-basis evidence and calendar snapshots.
2. Archive historical membership including delistings and symbol/security-identity
   changes; archive sector classifications with effective and knowledge intervals.
3. Retain original filings and each subsequent revision; extend separately proven
   news/catalyst archive adapters. Historical valuation stays disabled until historical
   price/denominator/share-basis reconciliation has its own accepted contract.
4. Run a bounded explicit-list cohort with adequate label maturity and report all
   missing channels, failures, membership limits and selection denominators.
5. Pre-register label policy, cohort, schedule and chronological train/validation/test
   dates. Purge using actual label maturity and leave the test period untouched.
6. Add walk-forward evaluation across multiple market regimes and accounting for
   overlapping observations. Do not pick thresholds using the held-out test set.
7. Only in a later milestone fit any calibrator on TRAIN, select on VALIDATION,
   lock its version, and evaluate once on TEST. Keep production HEURISTIC_PRIOR until
   independent evidence and explicit approval justify a calibrated release.

## Explicit policy statements

- Production Technical V2 policy changed: **NO**.
- Decision Engine weights changed: **NO**.
- Discovery weights changed: **NO**.
- Forecast weights/formula changed: **NO**.
- Valuation policy changed: **NO**.
- Historical replay uses future data: **NO**; future prices are evaluator-only.
- Historical universe is survivorship-free: **NO** for both validation runs.
- Forecast probabilities are calibrated after this milestone: **NO**.
