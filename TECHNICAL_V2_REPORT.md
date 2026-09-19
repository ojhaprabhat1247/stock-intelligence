# Technical Intelligence V2 implementation report

Baseline: `ae5a09f`. Continued the existing worktree without resetting partial implementation. No staging, commit, push, or changes to existing untracked debug/validation artifacts.

## Scope and phase completion

1. Correctness foundation: completed/as-of bar contracts; explicit interval conventions; bearish direction correction; WEAKENING consumption; final action authority; SPECIAL_OPEN reference price; finite sizing and allocated-cash cap.
2. Evidence contract: versioned typed families with direction, setup quality, confidence, coverage, raw metrics, source windows, reasons, provenance and fact ownership. Legacy record adapter remains explicit.
3. Structure and participation: causal pivots; deterministic bounded-span support/resistance zones; invalidation; 20-bar base geometry; compression; prior-bar volume baseline; contextual participation; close-times-volume turnover proxy; short-history discovery retention.
4. Lifecycle and trade plan: stable setup identity; frozen originating boundary; timestamped transitions; snapshot/restore; expiry after 60 subsequent completed bars; deterministic earliest-active-setup ownership; entry zone and structural stop; chase protection; method-labeled risk targets and cash sizing.
5. RS/context/weekly: aligned daily RS windows, comparable-window temporal change/acceleration, derived nonvoting Leadership, absolute benchmark and sector context, sector-versus-market evidence, completed calendar-aware weekly context.
6. Radar integration: production runner defaults to V2; lower-level legacy APIs remain compatible. Discovery candidates, final execution buckets, legacy qualification audit and next-session plans are distinct. Intraday strategy remains NOT_IMPLEMENTED.

## Files added

- app/technical_v2/__init__.py
- app/technical_v2/adapter.py
- app/technical_v2/bars.py
- app/technical_v2/context.py
- app/technical_v2/data_builder.py
- app/technical_v2/engine.py
- app/technical_v2/lifecycle.py
- app/technical_v2/models.py
- app/technical_v2/outputs.py
- app/technical_v2/structure.py
- tests/test_technical_v2_foundation.py
- tests/test_technical_v2_contracts.py
- tests/test_technical_v2_engine.py
- tests/test_technical_v2_invariants.py
- tests/test_technical_v2_wiring.py
- validate_technical_v2.py
- technical_v2_real_validation.json
- TECHNICAL_V2_REPORT.md

## Files modified

- app/analysis/decision_engine.py
- app/analysis/market_scan_runner.py
- app/analysis/multi_stock_scanner.py
- app/analysis/next_session_plan.py
- app/analysis/risk_engine.py
- app/analysis/scan_pipeline.py
- app/data/market_clock.py
- app/data/provider_router.py
- app/data/providers/angel_one.py
- app/data/providers/base.py
- app/data/providers/yahoo.py
- app/data/reference_price.py
- app/data/scan_data_builder.py
- scan_market.py

## Architecture and contracts

`BarContract` distinguishes interval, evaluation time, provider timestamp convention, availability basis, replay mode and exchange-calendar policy. Eligible frames retain bar_open_at, bar_close_at, observed_at, available_at and completed. Future/incomplete values are excluded before OHLC validation; invalid eligible core OHLC fails closed. Identical duplicates are deterministic; conflicting same-version candles fail closed. Strict replay requires observed/versioned rows and selects only the latest eligible revision, never the latest download indiscriminately.

Provider adapters explicitly declare SESSION_DATE or START. END-stamped input is normalized, including the shortened final session interval. LIVE describes present observation; RESEARCH_REPLAY explicitly assumes bar-close availability. STRICT_REPLAY does not invent observation history. The production builder explicitly permits a conservative end-of-date upper bound for already-past daily bars whose calendar year is unavailable; the affected dates and policy are exposed in provenance. This is not a claim to know those sessions' exact closing time. Current-day freshness and known-calendar conflicts still fail closed. Weekly evidence never uses that fallback to fabricate complete weeks.

The eight families are TREND_STRUCTURE, MOMENTUM_ACCELERATION, VOLUME_PARTICIPATION, BREAKOUT_BASE, VOLATILITY_COMPRESSION, RELATIVE_STRENGTH_LEADERSHIP, MARKET_SECTOR_CONTEXT, EXECUTION_RISK. Only the first five form bounded Technical evidence, with internal budgets 0.30/0.20/0.15/0.25/0.10. These are not eight Decision Engine votes. Duplicate family/fact ownership raises an error; references do not add confidence/coverage.

Existing Decision Engine horizon weights and action thresholds are unchanged. MARKET_RS and SECTOR_RS own their directional evidence. V2 Leadership is UNAVAILABLE as a directional channel; its configured weight remains reserved. Discovery score does not enter fusion. Context constrains execution, and risk remains a gate. Technical family confidence damping and existing Decision Engine damping are conservative reliability reductions, not calibrated probabilities.

## Structure, bases, volume, momentum

Pivots use three bars on each side, with pivot_at, confirmed_bar_at and confirmed_at. Availability takes the latest required observation, including revisions. Zones merge same-kind levels within a bounded 0.5 ATR cluster span, retain source pivots, touches, recency-weighted strength and confirmation, and expose distance in price/ATR/percent. Zone invalidation uses subsequent event bars, not download time.

Bases use a trailing 20-bar window. Width must be at most 8 ATR and endpoint displacement at most 65% of width; repeated resistance visits distinguish maturity. Contraction at or below 0.75 with repeated visits produces TIGHTENING. Duration, normalized width, support stability, entering trend, price location and confirmation are exposed. Lifecycle failure exposes BASE_INVALIDATED. These thresholds are deterministic initial policies, not empirically calibrated claims.

Participation uses current completed volume divided by previous up-to-20 completed bars, with minimum five usable observations and proportional coverage. RVOL >=1.5 is expansion; extreme >100x is unreliable. Zero/missing volume cannot confirm a breakout; bearish price context makes expansion bearish, not bullish. Recent participation change, volume contraction and turnover proxy are exposed. There is no spread/order-book or calibrated market-impact model.

Momentum consolidates RSI regime, MACD histogram direction/change and ADX strength; RSI >70 is not an automatic rejection. EMA alignment/pivots belong to Trend; oscillators/DI belong to Momentum; volume is owned once by Participation. Setup quality is separate from evidence coverage.

## Lifecycle and execution

States: NO_SETUP, BASE_FORMING, BREAKOUT_APPROACHING, BREAKOUT_ATTEMPT, BREAKOUT_CONFIRMED, RETEST, CONTINUATION, EXTENDED, FAILED_BREAKOUT, BREAKDOWN; expired setups reset after the documented 60-bar lifetime. One earliest active setup owns its frozen boundary until terminal/expiry policy permits replacement. No live provisional observation is promoted to completed confirmation.

Approaching is within one ATR below the boundary. A completed high challenge without adequate close/volume confirmation is ATTEMPT. Confirmation requires close above boundary +0.25 prior ATR, RVOL >=1.5, and participation confidence >=75. Above three ATR is EXTENDED. Subsequent hold around the prior level is RETEST; a higher close beyond prior peak +0.25 ATR is CONTINUATION. Loss of breakout/support tolerances produces failure/breakdown. The evaluated bar cannot move its own historical boundary or volume denominator.

Snapshots are JSON-serializable. `run_market_scan(..., technical_state_store=store)` resumes and returns checkpoints in the supplied mapping. Callers can persist this mapping; scan JSON also includes checkpoints. Same-bar replay is idempotent. Row hashes reject changed historical evidence when resuming a checkpoint; callers must replay from an appropriate earlier snapshot. A background persistence database is not added.

Entry zone is frozen breakout level -0.25 ATR through +0.75 ATR. Conservative sizing uses the upper zone price. Out-of-zone or extended prices wait; failed setups avoid. Structural support/base invalidation gets a 0.25 ATR buffer; stops wider than 8% reject. Current unreliable execution volume, adverse market/sector context or conflicting weekly context prevents qualification. T1/T2 are explicitly R_MULTIPLE projections (2R/3R); known overhead resistance before T1 prevents claiming adequate structural room. T3 is UNAVAILABLE. Fresh-quote and RR/room checks are rerun on each plan evaluation.

Quantity is min(floor(risk budget / per-share risk), floor(allocated cash / conservative entry)). No leverage is invented. Portfolio allocation, fees, spread, tick size and slippage remain future extensions.

## RS, weekly and discovery

Daily 21/63/126-session relative returns are calculated on aligned subsets only; optional benchmark history does not truncate stock structure history. Each available window exposes its five-session change and change-of-change. Short history exposes only supportable periods. Monthly/yearly labels are not used for intraday returns, and intraday execution is unavailable.

Benchmark and sector absolute EMA context distinguish relative outperformance in a falling environment. Sector-versus-market comparison is exposed. No breadth is fabricated. Weekly aggregation requires every expected exchange session, includes special-session/holiday rules and excludes incomplete weeks. Eight complete weeks support EMA8 context; otherwise weekly context is unavailable with reduced reliability.

Discovery is separate from execution and can retain new listings, monotonic trends, missing optional sector/weekly/News/Catalyst evidence, and stocks without executable pivots. Missing RS/weekly/volume evidence lowers confidence/coverage rather than adding fake confirmation. Execution states may be WAIT_FOR_BREAKOUT or NO_VALID_SETUP while discovery remains HIGH_POTENTIAL/EMERGING_LEADER. Duplicate universe symbols do not duplicate candidates.

`decision_state`/`execution_status` and `execution_buckets` are authoritative. Legacy qualified/watchlist/rejected lists remain explicitly labeled audit compatibility fields. Console final-action sections use execution buckets. BLOCK remains blocked in next-session plans.

## Adversarial self-audit

Concrete issues found and fixed before final regression:

- A partially wired V2 channel branch was in the Leadership adapter; moved it to Technical and verified Leadership's zero effective coefficient.
- Future malformed rows could change historical numeric dtypes; normalized eligible numeric types.
- Missing RS could leave discovery coverage overstated; coverage now reflects available windows without substituting missing channels.
- Missing current volume could leave executable entries available; execution now requires reliable current participation.
- Missing-volume warning could mask a failed setup; failure/chase gates now take precedence.
- Live downloads gave historical bars the same observation time, preventing zone invalidation based on that timestamp; event ordering and availability are now separate.
- Historical revisions could backdate transition availability; transitions use the latest required prefix availability and checkpoint hashes reject silent revision mixing.
- Equal-availability duplicate observations could be order-sensitive; deterministic observation tie ordering added.
- Shortened final-hour END candles needed session-anchored normalization.
- Short checkpoint continuations could retain an old setup without processing all new bars; resumption now requires 20 preceding context bars or fails closed.
- Closed holiday/weekend/special-session planning and console blocked counts now follow final execution authority.

Prefix invariance, batch-versus-checkpoint replay, idempotency, no caller mutation, duplicates, direction, final action, cash/risk caps, new listings, missing evidence, weekly completion and reserved weights are regression-tested. No Fundamental/Catalyst/News implementation was rewritten.

## Real validation

Attempted RELIANCE, BEL, TCS and TATASTEEL through the existing Yahoo provider/router and the V2 production runner. BEL uses a validation-only stock mapping and an explicitly unavailable sector; the production universe was not changed.

Real analysis did not complete. One-year history first exposed missing 2025 calendar coverage. After the explicit conservative past-date policy was added, verified-calendar conflicts remained. Six-month validation failed closed on 2026-03-19; three-month validation failed closed on 2026-06-26 for all four symbols. The last attempt is preserved in `technical_v2_real_validation.json`. The provider and calendar disagree; neither was silently overridden. There is no successful real-output plausibility or predictive-accuracy claim.

## Known limitations

- Real-data end-to-end validation is blocked by the existing provider/calendar disagreement.
- Intraday strategy is not implemented; contracts and causal candle support only.
- Strict replay needs appropriately versioned observations; technical safety does not establish whole-system fundamental replay safety.
- Thresholds are initial versioned engineering policies, not calibrated trading performance.
- One active setup per symbol/interval and one 20-bar base policy; no named chart patterns or cross-sector rotation universe.
- Caller-managed checkpoint persistence, no background state database.
- Turnover is a proxy; no depth/spread/market-impact or portfolio-wide allocation engine.
- T3 remains unavailable when there is no defensible structural method.
- Legacy qualification buckets remain for compatibility; consumers must use documented execution buckets for actions.

## Validation results
## Validation results

- Final targeted Technical V2 suite: `78 passed in 30.84s`.
- Final complete repository suite: `1112 passed, 1 external live-provider/environment failure in 73.37s`.
  The sole failure is `tests/test_benchmark_integration.py::test_live_nifty50_benchmark`.
  The test calls Yahoo directly. Its default yfinance cache could not open a
  local database; with a writable temporary cache, the provider request failed
  to connect to `query2.finance.yahoo.com` through the configured proxy. No
  Technical V2 assertion failed, and no test, provider validation, or calendar
  safeguard was weakened, skipped, mocked, or bypassed.
- Python compilation: passed.
- Real provider plumbing remains fail-closed. The preserved real-validation
  output blocks all four requested symbols because Yahoo supplied daily bars on
  calendar-verified NSE holidays: 2026-03-19 in the six-month attempt and
  2026-06-26 in the final three-month attempt. The verified calendar was not
  overridden; this is provider/calendar disagreement, not a Technical V2 logic
  failure or predictive-accuracy result.
- `git diff --check`: passed. No files were staged, committed, or pushed.