# Forecast / Probability Engine V1

Baseline: `ec617d3 Add valuation context engine V1`. Continued the five existing
uncommitted forecasting files without reset or replacement. No commit or push.

## Purpose and authority

Forecast is an informational research layer, applied after accepted evidence
and Decision. It adds `record.forecast`; it cannot change decision_state,
execution_status, trade_plan, execution buckets, risk veto or orders.
The existing Decision `forecasts` and `main_prediction` remain unchanged and
are not consumed as probability inputs. Consumers should use the new explicit
calibration contract rather than interpreting legacy scores as probabilities.

No forecasting accuracy, alpha, calibrated frequency or guaranteed return is
claimed. This milestone supplies causal inputs, bounded deterministic priors,
auditable uncertainty and a future evaluation boundary.

## Files

New relative to committed baseline (the first five were already in progress):

- `app/forecasting/calibration.py`
- `app/forecasting/engine.py`
- `app/forecasting/models.py`
- `app/forecasting/policy.py`
- `app/forecasting/scenarios.py`
- `app/forecasting/__init__.py`
- `app/forecasting/inputs.py`
- `app/forecasting/outputs.py`
- `app/forecasting/integration.py`
- `tests/test_forecast_math.py`
- `tests/test_forecast_engine.py`
- `tests/test_forecast_integration.py`
- `validate_forecast.py`
- `forecast_real_validation.json`
- `FORECAST_PROBABILITY_V1_REPORT.md`

Modified tracked file: `app/analysis/market_scan_runner.py` only. It carries the
same-fetch FundamentalHistory briefly in `_forecast_v1_history`, invokes Forecast
after Decision and sector decoration, then removes that private object before
public output. No additional provider or price requests are made by Forecast.

Protected Technical V2, Decision, Discovery, Valuation, risk and Sector Rotation
files are compared byte-for-byte with ec617d3 by regression tests.

## Architecture

- `models`: immutable evidence, horizon, volatility, regime, scenario and result contracts.
- `inputs`: existing accepted channel adapters, as-of financial recomputation,
  independently owned catalyst/news selection, same-scan volatility.
- `policy`: separately versioned fixed budgets and all research constants.
- `engine`: evidence eligibility, freshness, directional contributions,
  coverage, conflicts, confidence and horizon core requirements.
- `calibration`: one documented heuristic transformation and future calibrator protocol.
- `scenarios`: volatility-derived ranges separate from execution levels.
- `outputs`: JSON primitives, coarse display percentages, deterministic forecast
  ID, source versions, cross-horizon comparison and future-label contract.
- `integration`: one-way, per-record failure-isolated decoration.

## Horizons and ownership

| Channel | Short: 1–4 weeks | Medium: 1–3 months | Long: 6–12 months |
|---|---:|---:|---:|
| TECHNICAL | .30 | .18 | .05 |
| MARKET_RS | .20 | .14 | .05 |
| SECTOR_RS | .15 | .12 | .08 |
| LEADERSHIP reserved, unavailable | .15 | .12 | .07 |
| FUNDAMENTAL_QUALITY | .04 | .12 | .23 |
| FUNDAMENTAL_TRAJECTORY | .05 | .13 | .22 |
| CASH_FLOW | .02 | .07 | .15 |
| CATALYST | .07 | .08 | .04 |
| NEWS | .02 | .02 | .01 |
| VALUATION | .00 | .02 | .10 |
| Total configured budget | 1.00 | 1.00 | 1.00 |

These are Forecast policy weights, informed by existing Decision ownership.
Long-term event allocation is smaller and business allocation larger than Decision.
No Decision weight was changed. Forecast adds as-of filtering, freshness, source
quality, fractional coverage, conflict and maturity treatment; it does not simply
relabel existing Decision scores/probabilities.

Technical owns its existing composite, including momentum/base/breakout/volume.
Market RS and stock-versus-sector RS each own one vote. Derived V2 leadership is
excluded, retaining its unused budget; it cannot inflate confidence or coverage.
Sector Rotation remains explanatory context with no second directional vote.
Fundamental Quality retains the existing composite (including capital quality),
Trajectory and Cash Flow retain their existing accepted channel semantics. No
additional capital-quality score is added. These business channels are correlated;
V1 does not claim statistical independence. P/E and earnings yield never enter
directly: only directionally eligible Valuation V1 evidence is admitted.

Short requires Technical and >=10% coverage. Medium requires Technical or an
observed business channel and >=15%. Long requires an observed business channel
and >=15%. Missing core evidence gives UNAVAILABLE, null score/probabilities and
zero confidence, retaining informational coverage/audit. New listings can receive
partial short/medium forecasts without 126 sessions; long may be unavailable.

## Exact formulas

All channel confidence, coverage and source quality inputs use [0,100]. For each
time-valid, source-valid, available channel i with configured weight w_i:

```
k_i = coverage_i / 100
c_i = confidence_i / 100
q_i = source_quality_i / 100
age_i = (evaluation_time - observed_at) in calendar days
f_i = 2 ** (-age_i / (max_age_i / 2))
r_i = k_i * c_i * q_i * f_i
t_i = w_i * r_i * (score_i - 50)
directional_score D = 50 + sum(t_i)             # bounded [0,100]
coverage K = 100 * sum(w_i * k_i)
R = sum(w_i * r_i)
P = sum(max(t_i, 0))
N = sum(max(-t_i, 0))
conflict_ratio X = 2 * min(P,N)/(P+N)           # zero when denominator is zero
confidence C = 100 * .75 * R * (1 - .5*X) * G * H * V
```

Missing/rejected channels contribute zero to every sum. Configured budgets are
never redistributed. Zero-confidence/zero-quality inputs are not counted as
observed neutral evidence. Accepted adapters use source_quality=100 to represent
verified contract provenance, not empirical publisher accuracy; source confidence
and coverage remain distinct and may be low. Existing source confidence attenuation
is preserved; the additional Forecast attenuation is intentionally conservative.

`.75` is the heuristic model-maturity cap. Regime factor G: UPTREND=1,
TRANSITION=.95, DOWNTREND=.85, unavailable=.85. Regime modulates confidence/prior,
not stock direction. H=1 for valid volatility history with >=126 daily returns,
otherwise .8. V=.9 for an as-of, historically valid (when required) risk veto,
otherwise 1. These factors are policy choices, not fitted accuracy estimates.

Freshness maximum ages: Technical/Market RS/Sector RS/Leadership/Valuation 7 days;
Fundamental Quality/Cash Flow 550; Trajectory 200; Catalyst 90; News 30.
Beyond the limit, evidence is excluded. Within it, exponential attenuation applies.
Annual valuation carries its existing lower confidence and an explicit warning;
unreconciled annual valuation never becomes Forecast evidence.

States use D: >=75 STRONGLY_BULLISH; >=57 BULLISH; <=25 STRONGLY_BEARISH;
<=43 BEARISH; otherwise NEUTRAL, subject to horizon eligibility above.

The exact three-way prior transformation is:

```
x = (D - 50)/50
u = (C/100) * tanh(2*x)/tanh(2)
upside = .20 + .125*abs(u) + .30*u
neutral = .60 - .25*abs(u)
downside = 1 - upside - neutral
```

All probabilities are in [0,1] and sum to one. At D=50 or C=0 the prior is
(.20,.60,.20). Upside increases monotonically with D; downside decreases.
Bull/bear symmetry is intentional. Weak confidence shrinks toward this
neutral-dominant prior. This is not score/100. The original in-progress .35
directional coefficient was corrected to .30 because .35 could create negative
tail mass at full confidence and extreme scores. Grid tests cover the full domain.
Internal precision is retained; display rounds up/down to whole percentages and
assigns neutral the remainder so displayed percentages still sum to 100.

## Calibration and future evaluation

Available outputs are always HEURISTIC_PRIOR; unavailable ones are UNAVAILABLE.
PARTIALLY_CALIBRATED/CALIBRATED are reserved enum values, never emitted by V1.
There is no runtime switch that can certify calibration by assertion.
The future ForecastCalibrator protocol accepts horizon, raw_score, feature_bucket,
regime and as_of. Future bucket/isotonic/logistic/regime-conditioned implementations
must add versioned training artifacts, known training/label cutoffs and held-out
evaluation. No fake training or backtest calibration was introduced.

Forecast ID, versions, evaluation/reference timestamps, fixed evaluation sessions,
neutral band and class probabilities are retained for future labels. Short uses
20 forward sessions, medium 63, long 252 (the far endpoint of each displayed window).
Outcome is simple close-to-close return relative to the validated reference;
neutral boundaries are the scenario base band. Class labeling is ineligible when
reference or range is missing. Future labels must reconcile corporate actions,
session calendars and observation versions. Costs/dividends are not modeled here.

Later evaluation can measure directional hit rate, Brier/log loss, reliability
curves/ECE, forward return, adverse/favorable excursions, time-to-target and missed
winners/false positives, per horizon. None is computed without labels. Brier/log
loss measure more than calibration alone; see the primary
[scikit-learn calibration documentation](https://scikit-learn.org/1.8/modules/calibration.html).

## Scenarios and risk

Bull/base/bear heuristic weights equal upside/neutral/downside prior respectively.
Each has a directional thesis, range (when supported) and explicit invalidation.
Theses concern persistence/reversal of supporting evidence; leading channels and
conflicts are reported separately, so the same generic thesis is not claimed as
a company-specific causal prediction.

Existing completed daily bars are reused through Technical V2 BarContract and
eligible_bars. No fresh price download is made. Use the latest <=126 daily log
returns and their sample standard deviation (`ddof=1`). Minimum observations are
20/40/126 returns for short/medium/long ranges. ATR is not silently substituted
for return standard deviation. Missing/invalid/future/stale (>7 days) volatility,
zero variance or excessive horizon log-volatility produces unavailable ranges.

For horizon n=20/63/252, let s = daily_log_volatility*sqrt(n), b=.25*s and o=2*s.
Log-return bands: bull [b,o], base [-b,b], bear [-o,-b]. Convert endpoints to percent
using `100*expm1(endpoint)`. The displayed envelope is [-o,o] after transformation.
This assumes zero drift and constant volatility with square-root-time scaling.
Ranges are heuristic scenario envelopes, **not probability quantiles, expected
returns, confidence intervals or tail-loss limits**. Probability weights and
envelopes are not a fitted joint return distribution. Real tails may exceed them.
Long-horizon scaling is especially provisional; the assumptions are not generally
valid for financial returns (see [Bank of England research](https://www.bankofengland.co.uk/-/media/boe/files/working-paper/2017/forecasting-multidimensional-tail-risk-at-short-and-long-horizons.pdf)).

Trade-plan entry/stop/T1/T2/T3 remain separately labeled execution-plan levels,
never forecast price targets. Stop distance, when valid, is execution downside
context, not predicted loss or directional evidence. A strong forecast may coexist
with BLOCK/NO_VALID_SETUP/WAIT_FOR_PULLBACK. Forecast cannot create BUY_READY.

## Point-in-time and duplicate protections

- Every scored item needs source, observed_at <= available_at <= evaluation_time,
  aware timestamps, finite bounded inputs and freshness. Future evidence cannot
  affect past directional scores/probabilities.
- Technical/RS timestamps come from the completed source window and accepted
  Technical V2 calculation, not arbitrary fetch time. Strict replay requires
  OBSERVED_VERSIONED provenance, not assumed bar-close availability.
- Same-fetch financial history is filtered using the existing publication/period
  safety contract before recomputing accepted fundamental channels. Board time
  is not a publication fallback. A future annual row cannot affect prior outputs.
  An UNAVAILABLE service result cannot pass leftover cached history to Forecast.
  Conservative financial age uses the oldest of the latest contributing annual/
  quarterly observations; cash flow uses the latest annual observation.
- Strict replay never accesses current fundamental history, valuation or current
  sector classification, even if a caller marks them historical. No new fetch.
- Sector RS additionally requires an available explicit classification. UNKNOWN,
  missing/future classification or historical current-only classification is excluded.
- Results-derived catalysts and results news do not reuse financial changes.
  A mixed catalyst scalar is never naively subtracted; retained independently
  timestamped official events are reaggregated by the existing catalyst engine.
- News needs accepted horizon evidence, production provenance, complete retained
  event identity and causal publication/observation/revision clocks. Synthetic
  origins and current-only news in strict replay fail closed. No scalar broadcast
  replaces missing horizon news.
- Duplicate channel/horizon inputs are rejected. Overlapping fact IDs are counted
  once with stable canonical precedence (fundamentals/technical, catalyst, news).
  Alias leadership, technical internals, rotation, P/E and yield add no extra vote.
- Risk context must be causal before it can attenuate confidence. It is not a
  bullish/bearish channel and cannot override execution authority. Unverified or
  future risk context is also withheld from public forecast risks. Public reference
  prices and future-label eligibility independently enforce causal availability
  and the seven-day freshness limit, including for direct core callers.

## Conflicts and cross-horizon output

Each horizon exposes positive and negative owners, the conflict ratio, leading
contributions, rejected-input reasons and confidence components. Strong technical
with deteriorating business may support short-term while weakening long-term;
strong business with weak setup can show the opposite. PREMIUM_JUSTIFIED and
VALUE_TRAP_RISK retain Valuation V1's accepted scores; raw P/E is not reinterpreted.

Cross-horizon summary preserves three states with ALIGNED/DIVERGENT/PARTIAL/
UNAVAILABLE and a divergence reason. It never collapses them into a universal
forecast score. JSON contains no raw provider objects. Legacy records lacking an
aware evaluation clock receive the same three-horizon unavailable shape rather
than an invented timestamp. Per-record adapter failure does not stop the scan.

## Real-data validation

`validate_forecast.py` attempted the actual full runner with RELIANCE, public Yahoo
and existing NSE fundamentals enabled. The initial open-market attempt at
2026-09-24T09:53:59.067190+00:00 returned LIVE_PROVIDER_REQUIRED.
After the actual market close, an approved-network retry of 3-month history at
2026-09-24T10:02:37.769605+00:00 reached Technical V2 and was blocked by the existing
calendar check: `Candle on non-trading session: 2026-06-26`.
A 1-month partial-history full-runner attempt at
2026-09-24T10:03:35.123998+00:00 was also blocked:
`Candle on non-trading session: 2026-08-26`.
The sandbox network failure in between was retried with approved network access.

No safety gate was weakened, session clock moved, bad candle deleted or data
invented. The final blocked attempt is recorded in `forecast_real_validation.json`;
the preceding attempts are documented here. No current reference price, horizon
prior, scenario range or execution decision was generated. The calendar/data
disagreement is pre-existing and outside this Forecast milestone. Tests establish
contract behavior, not real forecast accuracy. `--period` selects the validator's
explicit history window; the default remains 3mo.

## Validation

- Forecast: **104 passed** (22 math, 50 engine, 32 integration).
- Valuation: **131 passed**.
- Discovery: **42 passed**.
- Technical V2: **78 passed**.
- Fundamentals: **42 passed**.
- Decision/runner/sector group: **212 passed**. Exact files: test_decision_engine.py,
  test_decision_precision.py, test_fixed_weight_scoring.py, test_market_scan_runner.py,
  test_market_scan_fundamental_integration.py, test_discovery_runner_integration.py,
  test_live_scan_safety.py, test_broad_market_scan.py, test_sector_rotation.py.
- Full suite after final changes: **1533 passed in 79.66s (0:01:19)**, no skips or failures.
- `python -m compileall app -q`: PASS, exit 0. Validator py_compile also passed.
- `git diff --check`: PASS, exit 0 (runner LF/CRLF notice only).
- Final `git status --short`:

```text
 M app/analysis/market_scan_runner.py
?? FORECAST_PROBABILITY_V1_REPORT.md
?? app/forecasting/
?? forecast_real_validation.json
?? tests/test_forecast_engine.py
?? tests/test_forecast_integration.py
?? tests/test_forecast_math.py
?? validate_forecast.py
```

## Remaining limitations

No empirical calibration, labeled forecast archive, measured accuracy, fitted
return distribution, dividend/cost model or bank-specific new forecast policy.
Business channel semantics and correlations are inherited from the existing
fundamentals engine. Long-term volatility scaling and horizon priors require
prospective/walk-forward evaluation before stronger statistical claims.
Strict replay intentionally has limited coverage. Current NSE valuation remains
unavailable directionally without verified classification/share reconciliation.
No live-provider credentials were configured by this milestone.

Technical V2 behavior changed: **NO**.
Decision Engine weights changed: **NO**.
Discovery V1 weights changed: **NO**.
Forecast can change decision_state: **NO**.
Forecast can override risk veto: **NO**.
Probabilities are statistically calibrated: **NO**.
Historical replay uses future data: **NO**.

No commit or push.
