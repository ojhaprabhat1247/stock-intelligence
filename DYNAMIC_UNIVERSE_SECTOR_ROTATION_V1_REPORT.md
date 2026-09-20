# Dynamic Broad-Market Universe + Sector Rotation V1

Continues the existing uncommitted implementation over `c03237e`. No reset,
clean, stage, commit, or push. Existing fixed-symbol interfaces remain available.

## Entry point and universe policy

`app.analysis.broad_market_scan.run_broad_market_scan` loads a current universe,
selects a bounded deterministic subset, and calls the existing V2 scan pipeline.
It supports daily bars only and rejects deep attachment mode. The default price
provider remains the existing runner default; the universe source is independently
the public current Angel Instrument Master. No import-time network access.

The master snapshot reuses its existing lock, 12-hour cache and retrieval path.
Universe records carry provider, token, series, observation/availability times,
and a snapshot hash. These are retrieval times, not exchange publication dates.

Audit fix: universe_version hashes canonical sorted unique instrument content
under universe-content-v1. Fields: symbol, exchange, trading_symbol, instrument_type,
series, token, lot_size, tick_size, active, sector, industry, plus name and expiry.
Retrieval timestamps, provider provenance and arbitrary operational metadata are
excluded. Identical content fetched later has the same version; membership or
material instrument changes alter it. Observation/availability fields and all
snapshot freshness checks remain separate and unchanged.

Eligibility: normalized NSE records, EQ series and exact SYMBOL-EQ trading
symbol; positive numeric token, valid optional positive integer lot size;
accepted cash instrument types are blank/EQ/EQUITY/CASH/STK. Explicit inactive
records, expiry-bearing derivatives, other instrument types, non-NSE records,
non-EQ series and malformed records are excluded with counts. Standard provider
values are validated before normalization/grouping. Bad siblings do not remove
valid records. Exact duplicates collapse; conflicting identities for the same
exchange/symbol are all excluded. Ordering is alphabetical and independent of
provider row order. Include filter, then exclude filter, then max_symbols apply;
exclude wins and missing include requests are reported.

By default ETF/ETN/MUTUALFUND/MF types and symbols containing ETF or ending BEES
are excluded. Naming is only a heuristic: opaque EQ-series funds may remain,
and name-based false exclusions are possible. Do not claim ETF-free coverage.
Active trading, liquidity and normalized tick size are not inferred from presence.

ConfiguredUniverseProvider is an explicit small-universe fallback, never an
automatic replacement for failed dynamic data. Existing get_stock_config behavior
is unchanged. UniverseService rejects future or more-than-12-hour-old snapshots.

## Historical safety

HISTORICAL_REPLAY returns HISTORICAL_UNIVERSE_UNAVAILABLE without contacting the
current provider. No verified membership snapshot implementation exists in V1;
current constituents cannot establish survivorship-free replay. Sector config is
also current-only. Strict bar replay still requires verified versioned availability.

## Sector coverage

Only STOCK_UNIVERSE / SECTOR_BENCHMARKS mappings are used. Unsupported spot index
resolvers leave sector benchmark absent. No sector inference from names/symbols.
UNKNOWN retains zero classification confidence. Classification confidence 100
means an explicit project mapping, not calibrated accuracy.

Live public master validation retrieved 151,599 master records at
2026-09-20T19:04:36.973884+00:00 and retained 2,587 eligible symbols. Ten have existing
project mappings: HDFCBANK, HINDUNILVR, ICICIBANK, INFY, MARUTI, RELIANCE, SBIN,
SUNPHARMA, TATASTEEL, TCS. Full extracted-universe mapping coverage: 0.3865481252%.
This is incomplete. Per-run metadata reports the selected subset's coverage,
which can differ substantially. This check fetched the public master only,
not thousands of price histories and not any trades.

## Sector rotation method

Policy: sector-rotation-research-v1.0. Uses eligible_bars (completed, as-of-safe,
validated candles) and existing daily freshness checks. Missing/invalid/stale
benchmarks or mismatched final session dates return UNAVAILABLE. No constituents
or sector breadth are fabricated.

Reuses Technical V2 relative_strength with aligned exchange-session dates:

- Windows: 21, 63, 126 matched sessions, requiring 22, 64, 127 observations.
- Relative return: 100 * [(sector_now/sector_then - 1) -
  (market_now/market_then - 1)], in percentage points.
- Level: mean available window relative returns.
- Change: current fixed-21-session RS minus that measure five sessions earlier.
- Numeric RS acceleration already remains in per-window inputs; the existing
  improvement/weakening label is also exposed.
- Confidence and coverage: available windows / 3 * 100. These are heuristic
  history coverage, not forecast probability.
- Reporting RS score reuses Discovery's existing RS transform.

State rules: neutral_band=0.5 percentage points; change_band=0.1.
If change > 0.1, LEADING when level > 0.5, otherwise IMPROVING.
If change < -0.1, LAGGING when level < -0.5, otherwise WEAKENING.
Otherwise LEADING above 0.5, LAGGING below -0.5, NEUTRAL within the band.
Threshold equality belongs to the unchanged/neutral branch. If temporal change
is unavailable, only the level branch applies. No useful window => UNAVAILABLE.

Output includes per-window sector/market returns, relative returns, trend/change,
coverage, confidence, quality, evaluation/availability times, benchmark tickers,
providers, matched-session count and availability basis. Breadth is explicitly
UNAVAILABLE_NO_VERIFIED_CONSTITUENTS. Execution authority is false.

## No extra vote

Sector Rotation is explanatory context inside the existing Discovery SECTOR_RS
family. Stock-versus-sector RS remains the score owner. Rotation has zero additive
coefficient and changes neither score, confidence nor coverage. Strong sector
context cannot rescue missing stock-versus-sector evidence. Tests compare every
Discovery lane before/after enrichment, and protect accepted scoring files against
c03237e. Technical V2's embedded discovery score is not used as another family.

## Acquisition and isolation

Default max_symbols=50 (hard maximum 500), batch_size=10, symbol pause=0.25s,
batch pause=1s, provider-attempt pause=0.5s. These are operational defaults, not
claimed vendor quota guarantees. Sequential acquisition has no network fan-out.
Each OHLC provider fallback attempt is paced. Live quote acquisition retains the
existing verified shared streaming service and is paced at the route boundary.
Provider-internal bounded retry/backoff and request chunking remain unchanged;
acquisition_request_count counts routed attempts, not every internal HTTP call.

OHLC provider instances are reused per scan; Angel OHLC receives the same master
object used by universe loading. Benchmarks (including failures) are cached for
the scan by exchange/ticker/provider-chain/period/interval. Rotation computes once
per sector. No persistent price cache or exchange-wide rate-limit coordinator.

One acquisition/validation failure produces a blocked record and later symbols
continue. Broad output uses safe error classes rather than raw provider exception
text. The existing scanner also isolates analysis failures. Provider availability
cannot be inferred from a successful public master download.

New listings with at least six valid completed core bars remain eligible for
analysis. Missing 126-session history alone is not a rejection criterion; existing
V2 partial-history coverage/confidence applies. A 25-session stock is verified
end-to-end. Five-session core history fails closed. Eligibility does not guarantee
Discovery retention, a valid trade setup, or BUY_READY.

## Metadata definitions

universe_metadata includes source/version/policy, provider input count, eligible
universe size, selected/requested count, analyzed eligible count, blocked failed
count, acquisition/validation failed counts and phase-tagged records, execution rejected count, per-reason
universe rejection counts, mapping/benchmark coverage, snapshot times/PIT status,
selection exclusions/deferred count, controls, provider names, and request count.
`rejected_count` here counts excluded master records; it is distinct from the
existing top-level execution rejection count. `failed_symbols` lists data-builder
failures with phase ACQUISITION (building/fetching inputs) or VALIDATION
(validate_and_capture after acquisition). acquisition_failures and validation_failures
partition that list; acquisition_failed_count and validation_failed_count count
each partition. Overall failed_count still counts all runner blocked records.
Existing blocked record fields and one-symbol isolation are unchanged. Only error
class, symbol and phase are exposed in these failure lists, not raw exceptions.
No giant provider payload is serialized.

## Validation

Two-blocker audit-fix validation: dynamic universe 53 passed; broad scan 8 passed;
sector rotation 17 passed; Discovery 42 passed. Full suite: 1233 passed in 72.85s
using the same supported temporary yfinance cache setting shown below. compileall
and git diff --check passed. No scoring, lane logic or weights changed. Prior
milestone validation results follow for historical context.

Project virtual environment: .venv/Scripts/python.exe.

- tests/test_dynamic_universe.py: 37 passed.
- tests/test_sector_rotation.py: 17 passed.
- tests/test_broad_market_scan.py: 6 passed.
- tests/test_discovery*.py: 42 passed.
- tests/test_technical_v2*.py: 78 passed.
- Decision/precision/fixed-weight/runner/fundamental integration/provider router/
  scan builder/master group: 201 passed.

Unconfigured full-suite run: 1 failed, 1214 passed. The existing live Nifty test
could not open the external default yfinance cache database, even after narrow
permission approval. Using yfinance's supported set_tz_cache_location with a fresh
writable temporary directory fixed the isolated live benchmark test (1 passed).
No test mocking, skipping, or production configuration change was used for that.
Final full suite with that supported temporary-cache setting: 1215 passed in
64.03 seconds. Command:

```powershell
.\.venv\Scripts\python.exe -c "import tempfile, yfinance, pytest; yfinance.set_tz_cache_location(tempfile.mkdtemp(prefix='stock-intelligence-yf-')); raise SystemExit(pytest.main(['-q']))"
```

compileall app: passed. git diff --check: passed (existing LF/CRLF notices only).

## Remaining limitations and scope

Current membership only; no survivorship-free history, authoritative full sector
taxonomy, complete ETF/fund classifier, liquidity gate, constituent breadth, or
statistically calibrated rotation thresholds. Alphabetical bounded selection is
not a representative or liquidity-ranked market sample. In-session scans retain
the existing strict live-quote/as-of rules; long sequential scans may fail closed
when quotes are outside the fixed evaluation clock. This milestone does not
relax execution freshness or recalibrate any strategy.

Technical V2 scoring/lifecycle behavior unchanged; its acquisition adapter gained
optional dynamic configs, shared provider instances and pacing. Decision Engine
behavior unchanged. Discovery V1 lane weights unchanged. Full sector coverage: no.
Historical universe survivorship-free: no. No commit or push.
