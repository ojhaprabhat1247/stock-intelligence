# Sector classification boundary and rotating universe selection V1

Baseline: `10fb371` (clean working tree on entry). No commit or push.

## Outcome and evidence limits

Broad scans now default to deterministic rotating coverage instead of repeatedly
selecting the alphabetical prefix. Classification accepts explicit reference
providers with provenance, stable content versions, precedence and conflict
audit. Current-only classifications cannot authorize historical replay.

Sector coverage itself has **not increased**. Repository inspection found only
the ten existing `STOCK_UNIVERSE` mappings and `SECTOR_BENCHMARKS`. There is no
additional verified bundled dataset. Angel's existing universe adapter supplies
no sector/industry classifications. NSE announcement normalization retains a raw
`smIndustry` field, but provides neither a complete sector reference dataset nor
a verified crosswalk to these sector IDs. It is not used to infer sectors.
No scraping, company-name inference, ticker inference or invented mappings were
added. Synthetic reference records in tests are not production classifications.

This improves selection coverage and auditability. It does not establish better
forecast accuracy, profitability or statistically calibrated confidence.

## Files

Created:

- `app/data/universe/selection.py`
- `tests/test_sector_classification.py`
- `tests/test_universe_selection.py`
- `validate_universe_selection.py`
- `universe_selection_real_validation.json`
- `SECTOR_COVERAGE_SELECTION_V1_REPORT.md`

Modified:

- `app/data/universe/sectors.py`
- `app/analysis/broad_market_scan.py`
- `app/discovery/integration.py`
- `tests/test_broad_market_scan.py`

## Classification and provenance

Production default: `ConfiguredSectorProvider`, source `PROJECT_SECTOR_CONFIG`.
Existing symbol/sector/benchmark mappings are preserved. Confidence 100 denotes
explicit project configuration, not independently measured statistical accuracy.
`ReferenceSectorProvider` accepts explicitly supplied verified reference rows;
it does not download data or certify its truth. `CompositeSectorProvider` accepts
an ordered list of providers. For backward-compatible extension, supply the
configured provider first, then the reference provider.

First available, valid, non-UNKNOWN classification wins. All providers are
examined for contradictions. Differing sector IDs or conflicting nonempty
industries are recorded with source, provider position, winner and alternative.
Missing industry is not filled from a lower-priority source. UNKNOWN is absence,
not a contradictory sector. Provider failures are isolated and audited using
error classes; raw exception messages are not exposed.

Versions hash canonical material mappings (symbol, sector ID/name, industry,
source, confidence, benchmark), independent of retrieval timestamps and row
ordering. Composite versions also include provider precedence. Classification
records expose observation/availability timestamps, version and current-only
historical status. Unknown records retain zero confidence and no benchmark.
Unsupported benchmark resolvers remain absent, preserving existing policy.

Coverage contains mapped/unknown/total counts, percentage, mapped-source
breakdown, classification version, conflict count and a bounded conflict sample.
The runner preserves existing selected-subset `sector_coverage` semantics and
adds separately labeled `selected_sector_coverage` and `universe_sector_coverage`.
Full-universe classification happens once per run; providers should read a
preloaded reference snapshot, not issue a network request per symbol.

## Selection and cursor contract

Implemented strategies: `ALPHABETICAL` and `ROTATING_BATCH`. Default broad-runner
strategy: `ROTATING_BATCH`. The old `filters.select_symbols` helper is unchanged.
Liquidity-aware and sector-balanced selection are deliberately not implemented:
there is no authoritative selection-stage liquidity source, and sparse sector
coverage should not give ten mapped symbols disproportionate representation.
UNKNOWN sector symbols remain fully eligible.

The rotating ring sorts by SHA256(seed + symbol), with symbol tie-breaking.
This is deterministic ordering, not a liquidity or investment-quality score.
Default seed is `stock-intelligence-v1`. There is no RNG or hidden mutable state.
Universe version, filtered pool and seed identify the pool version. With the
same universe, controls, seed and cursor, results are identical.

`SelectionCursor` is serializable and carries pool version, offset, completed
ring wraps (`completed_cycles`), last ordering key and selection policy version.
For pool size N and count=min(max_symbols,N), selection takes count consecutive
ring positions; next offset=(offset+count) mod N. Within-batch duplicates are
impossible. Ring wraps are not evidence of successful price analysis. Progress
explicitly reports traversal position, not cumulative unique successful scans.

When membership, filters or seed change, rebase immediately after the prior last
key in the new ring and reset wrap accounting. Expose `cursor_rebased` and its
reason. Removed last symbols still have a usable ordering anchor. Empty pools
remain safe. No offset from an old pool is silently interpreted as the same
membership position. Invalid cursors fail explicitly.

Caller must pass `next_cursor` into the following call. No persistence is
implemented or implied. Omitting the cursor restarts the deterministic first
batch. The runner does not write a state file. Caller-owned persistence should
save the returned cursor only after handling the completed output.

```python
first = run_broad_market_scan(100000, 1, controls=ScanControls(max_symbols=50))
second = run_broad_market_scan(
    100000, 1,
    controls=ScanControls(max_symbols=50),
    selection_cursor=first["universe_metadata"]["next_cursor"],
)
```

For a stable eligible pool, passing each next cursor covers every symbol within
ceil(N/max_symbols) runs, regardless of starting offset. Failures do not hold
the cursor or prevent later symbols; failed symbols become eligible again on
later traversal. Successful analysis of every symbol is not guaranteed.
Arbitrary continuous membership/filter/seed changes cannot guarantee a fixed
coverage horizon; stable hash ordering preserves forward motion across ordinary
membership changes.

Existing eligibility runs first, then include, then exclude (exclude wins),
then selection and the cap. The 500-symbol hard maximum remains. ScanControls
`batch_size` still governs acquisition pacing, independently of selection.
Custom strategy objects must select unique members of the eligible filtered
pool within max_symbols or the runner rejects their output.

## Historical and scoring safety

All V1 classification providers return UNKNOWN for historical replay. The
classification boundary blocks calls to injected current providers in replay.
Retrieval dates do not establish historically valid sector membership. No
historical classification archive or research-assumption bypass is added.
UniverseService still returns HISTORICAL_UNIVERSE_UNAVAILABLE without fetching
current membership. No survivorship-free claim is made.

The Discovery adapter also refuses SECTOR_RS from records carrying V1 sector
classification during strict replay. This closes reuse of a current decorated
record as historical evidence. Legacy records without this metadata retain their
existing behavior; this is not certification of their historical sectors.

There is no new evidence family or coefficient. Existing stock-versus-sector
SECTOR_RS remains the only scoring owner; sector rotation remains zero-additive
context. Technical V2 and Decision Engine files/behavior are unchanged. All
Discovery lane weights are unchanged. Existing baseline byte-comparison tests
protect the accepted engines and scoring policy.

## Real reference validation

Public Angel master retrieved at 2026-09-22T23:35:39.404334+00:00
(2026-09-23 05:05:39 IST), with 152,598 source records and 2,587 eligible symbols.
The sandbox denied the first public fetch; the approved network retry succeeded.
No prices, broker account data, orders or trade actions were requested by this
validation script.

| Metric | Before | After |
|---|---:|---:|
| Mapped | 10 | 10 |
| UNKNOWN | 2,577 | 2,577 |
| Coverage | 0.3865481252% | 0.3865481252% |
| Classification sources | PROJECT_SECTOR_CONFIG: 10 | PROJECT_SECTOR_CONFIG: 10 |
| Conflicts | 0 | 0 |

Classification/provider errors: zero. First 50-symbol batch begins VEDAVAAG,
AGROPHOS, ABREL, STAR, KRN. Next batch begins ORIRAIL, ACL, PENIND, APLAPOLLO,
AGARWALEYE. Batches differ and have zero overlap. Synthetic cursor offset 2,585
with cap 50 wraps to 48 with 50 unique selections. Traversing this exact snapshot
selected all 2,587 symbols in 52 batches. This is membership selection validation,
not 2,587 completed stock analyses. Full samples and hashes are in the JSON file.

## Validation results

- Classification and selection: **63 passed** (40 classification, 23 selection).
- Dynamic universe: **53 passed**.
- Broad-market scan: **10 passed**.
- Sector rotation: **17 passed**.
- Discovery (`tests/test_discovery*.py`): **42 passed**.
- Technical V2 (`tests/test_technical_v2*.py`): **78 passed**.
- Decision/runner group: **210 passed**. Exact files: test_decision_engine.py,
  test_decision_precision.py, test_fixed_weight_scoring.py,
  test_market_scan_runner.py, test_discovery_runner_integration.py,
  test_scan_data_builder.py, test_live_market_scan_pipeline.py,
  test_market_scan_fundamental_integration.py, test_live_scan_safety.py.
- Full suite with approved network access: **1298 passed in 115.45s (0:01:55)**.
- `python -m compileall app -q`: passed (exit 0).
- `git diff --check`: passed (exit 0; Windows LF/CRLF notices only).

Initial sandbox full-suite result: **1 failed, 1297 passed in 131.43s**.
The sole failure was the existing `test_live_nifty50_benchmark`: sandbox proxy
connection to Yahoo was blocked. No test was skipped or mocked to hide this.
The full suite was rerun with approved network access.

Full suite uses the existing documented supported temporary yfinance cache:

```powershell
.\.venv\Scripts\python.exe -c "import tempfile, yfinance, pytest; yfinance.set_tz_cache_location(tempfile.mkdtemp(prefix='stock-intelligence-yf-')); raise SystemExit(pytest.main(['-q']))"
```

## Remaining limitations and next useful work

The sector data bottleneck remains: a verified external reference dataset with
explicit taxonomy/provenance is needed before real coverage can expand. Historical
sector and membership snapshots must be archived before historical correctness
can be claimed. Instrument Master does not prove liquidity or active trading;
the existing ETF naming filter is incomplete, so opaque fund symbols can remain.
Cursor persistence, parallel-run ownership and successful-scan coverage tracking
belong to a future caller/persistence layer. End-to-end live price scanning and
out-of-sample forecasting improvements have not been demonstrated by this work.

Technical V2 behavior changed: **NO**.
Decision Engine behavior changed: **NO**.
Discovery V1 lane weights changed: **NO**.
Sector coverage complete: **NO**.
Historical sector classification point-in-time verified: **NO**.
Universe selection survivorship-free historically: **NO**.

## Final working-tree inventory

```text
 M app/analysis/broad_market_scan.py
 M app/data/universe/sectors.py
 M app/discovery/integration.py
 M tests/test_broad_market_scan.py
?? SECTOR_COVERAGE_SELECTION_V1_REPORT.md
?? app/data/universe/selection.py
?? tests/test_sector_classification.py
?? tests/test_universe_selection.py
?? universe_selection_real_validation.json
?? validate_universe_selection.py
```

`git diff --name-only 10fb371 -- app/technical_v2 app/analysis/decision_engine.py
app/discovery/engine.py app/discovery/scoring.py` returned no changed files.
