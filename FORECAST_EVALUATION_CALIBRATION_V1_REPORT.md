# Forecast Evaluation & Calibration Infrastructure V1

Baseline: `3fa9da41724d286f08baad96c7cdc5e1d5294175` (`master`).
Branch: `codex/forecast-evaluation-calibration-v1`. Evaluation infrastructure only.

## Architecture and boundaries

`app/evaluation/` consumes immutable `ReplaySnapshot` and existing `ForwardOutcome`
artifacts. It imports the existing multiclass metrics, canonical serialization,
hashing, trading-session label helpers, `TimeSplit`, `WalkForwardFold`, and fold
validation. It does not implement another replay/backtesting engine. No production
engine imports this package. Only new evaluator files, tests and this report change.

| Module | Responsibility |
| --- | --- |
| `dataset.py` | Frozen forecast/outcome identity join, maturity, PIT dimensions, exclusions, dataset fingerprint |
| `policy.py` | Versioned sample, bin, clipping, threshold and research fit policy |
| `metrics.py` | Binary one-vs-rest reliability, thresholds, skill, dispersion and entropy |
| `temporal.py` | Existing chronological windows plus actual label-availability purge |
| `calibration.py` | Immutable train-only Platt research artifact; no production authority |
| `report.py` | Horizon/split/slice reports, independent fold fits, raw/candidate comparison |
| `forecast_evaluation.py` | Offline CLI reading existing completed replay runs |

Dataset rows bind snapshot ID, symbol, aware evaluation time, forecast engine/policy
version, horizon, full raw distribution, confidence/coverage (0–100), mode/source,
heuristic status, forecast-time slice attributes and the original forward outcome.
`forward_return` is the stock's simple price return; `benchmark_forward_return` is
the market return and `excess_return` is stock minus benchmark. All observed return
fields come exclusively from the forward label. Missing benchmark returns remain
missing; no winner label is inferred without the benchmark when required by policy.

### Correct probability target

Forecast V1's probability event uses its frozen volatility-defined neutral band.
Existing backtesting/discovery labels use separate fixed return thresholds. These
are different events. The dataset preserves `outcome.realized_class` and `hit`
unchanged and derives `forecast_target_class` from the matured forward return and
the forecast's own frozen `evaluation_contract.neutral_band_pct`:

- UPSIDE: return percent strictly above the upper boundary.
- DOWNSIDE: return percent strictly below the lower boundary.
- NEUTRAL: both boundaries included.

The target policy is versioned as
`frozen-forecast-band-v1.0-strict-outside-inclusive-neutral`. An absent/ineligible
forecast contract excludes the row. Invalid bands/session counts are rejected.
Multiclass metrics are reused with a transient copy containing this target class;
the forward label and raw forecast remain immutable. Existing fixed-threshold
winner detection is reported separately, with an explicit warning that upside
probability is not excess-return winner probability.

## Label maturity and strict data behavior

Labels must join the exact snapshot/symbol/time/horizon/policy. AVAILABLE labels
require all 20/63/252 sessions, exact required exchange session close, and
`forecast_time < end_at <= label_available_at <= evaluation_as_of`. Session counts
are verified using existing calendar helpers, including holidays/special sessions.
Calendar absence fails closed. Partial or late labels are excluded, not estimated.
Missing labels for every requested horizon remain explicit exclusions.

The evaluator requires the same `VERIFIED_ARCHIVED_VERSIONS` feature attestation
and comparable reference-price basis as strict replay. It does not acquire bars or
call current providers. Outcomes retain the existing label builder's observed,
comparable forward-vintage contract; they are never used as historical features.
Checksummed snapshots/configurations and label counts are checked on CLI load.
Content hashes provide audit integrity, not proof that a provider attestation is true.

## Metrics and interpretation

Existing multiclass Brier (sum over classes, range 0–2), log loss, accuracy,
confusion matrix, classwise/top-label ECE and sharpness remain reused. Binary
one-vs-rest reports add Brier (range 0–1), two-sided clipped log loss, ECE, MCE,
positive rate, mean probability, observed frequency, probability standard deviation
and mean Bernoulli entropy in nats. Endpoint probabilities 0 and 1 are valid;
clipping affects log loss only (default `1e-15`). No empirical success follows from
synthetic correctness tests.

Thresholds default to 0.5, 0.6 and 0.8, with `p >= threshold` predicting positive.
Each includes TP/FP/TN/FN, accuracy, precision, recall, specificity and FPR over all
actual negatives. Zero denominators return null. Accuracy never stands alone.
Winner recall/FPR use existing `hit` labels separately from probability reliability.

Brier skill uses only a constant base rate frozen from that horizon/target's TRAIN
observations, applied to VALIDATION/TEST. It is null without a training split or
when baseline Brier is zero. The evaluation sample's own prevalence is never used
to construct its baseline. Metrics are **unweighted**, one event per horizon; no
undocumented weighted Brier or horizon pooling is supported.

Calibration slope/intercept and bucket confidence intervals are explicitly
UNAVAILABLE for inference: labels overlap and cross-sectional observations share
market shocks. An independence assumption would be misleading. Research Platt
coefficients are clearly separate fitted parameters, not inferential slope claims.
Future defensible inference needs a frozen time/symbol clustering or block-bootstrap
policy, uncertainty assessment and adequate independent support.

## Buckets and sample policy

Equal-width deterministic bins default to ten: [0,.1), [.1,.2), …, [.9,1]. Each
remains visible with bounds, inclusivity, count, mean probability, observed frequency,
signed gap `observed - predicted` and sample state. Positive gaps indicate
underprediction; negative gaps indicate overprediction. Empty values are null.
ECE weights absolute gaps by count; MCE is the maximum occupied-bin gap. Bins are
never silently merged, and neither metric certifies calibration.

Default observation-count states are configurable through `EvaluationPolicy`:

| Count | State |
| --- | --- |
| 0–19 | INSUFFICIENT |
| 20–99 | LOW_SAMPLE |
| 100+ | SUFFICIENT |
| Bucket below 20 | INSUFFICIENT |
| Missing PIT dimension | UNAVAILABLE |

SUFFICIENT describes count only, not independence, performance or well-calibrated
probabilities. Overall status is INSUFFICIENT_DATA when no evaluated horizon/split
reaches the count minimum. All split/horizon states remain visible individually.
Coverage is admitted rows divided by frozen forecasts in the horizon/window,
including missing/immature/purged outcomes. Slice coverage describes the admitted
slice cohort. CLI replay coverage uses the runner's exact requested-event count,
when present; it never multiplies a changing historical universe by schedule length.

## PIT slices

Reports separate horizon and chronological split; within each they retain fixed
confidence/coverage bands, upside-probability bands, forecast month, regime, sector
and discovery state. Only frozen forecast-time metadata is inspected.

Regime is the value consumed by Forecast V1 in frozen confidence components and
requires causal completed/available stock endpoints. Discovery state requires
matching frozen symbol and evaluation time. Sector requires verified historical
classification, source/version, symbol, availability and validity interval plus
taxonomy scheme identity; schemes are not pooled. Today's classification is never
looked up. The baseline replay adapter omits sector scheme from its frozen payload,
so those legacy snapshots conservatively show UNAVAILABLE for sector slicing.
An eventual scheme-preserving upstream snapshot contract can enable this slice
without changing this evaluator or backfilling current sectors.

## Chronological validation and research calibration

Only existing purged `TimeSplit` contracts are accepted: TRAIN predictions/labels
finish before VALIDATION starts; VALIDATION predictions/labels finish before TEST.
Actual label availability must also satisfy each window's `labels_end`. Rows outside
windows or after maturity cutoffs are explicitly listed. Assignment/sorting is by
forecast time and deterministic symbol identity; shuffled CV is unsupported.

Platt fits only TRAIN, independently by horizon/target. The fixed method is logistic
regression of outcome on clipped probability logit, with L2=.01 on slope/intercept,
Newton steps, line search and convergence checks. It uses existing NumPy, adding no
dependency. Default minimums are 200 train observations, 20 of each outcome class,
and three distinct input probabilities. Insufficient support yields INSUFFICIENT_DATA;
optimization failure yields UNAVAILABLE. No fit/regularization/method selection
uses VALIDATION or TEST. TRAIN+VALIDATION fitting is deliberately unsupported in V1.

The artifact retains coefficients, method, clipping/L2 configuration, target,
horizon, fit availability cutoff, TRAIN count/fingerprint, split identity,
`research_only=true`, and `production_authority=false`. The fit cutoff must follow
TRAIN maturity and precede VALIDATION. There is no production loader or write path.
Isotonic is deferred: no scikit-learn dependency or independent-support policy is
added solely to fit another research method.

Comparison labels are `RAW_HEURISTIC_PRIOR` and
`RESEARCH_CALIBRATED_CANDIDATE`. VALIDATION/TEST compare binary Brier, log loss,
ECE and reliability curves for the exact same target/rows. A candidate is a binary
research estimate, not a normalized replacement for the production three-class
distribution. No training-fit metrics are presented as candidate generalization.

Walk-forward uses existing fold ordering and freeze contracts, fits a fresh candidate
in each fold and reports folds independently. A later expanding TRAIN may contain
earlier resolved events; future-fold outcomes never fit an earlier fold. Fold
freezes before TRAIN labels mature cannot fit a candidate. No automatic averaging
across reused/overlapping folds or test-based candidate selection is performed.

## Audit and CLI

Canonical JSON and SHA-256 digests cover ordered snapshot IDs, complete label
content/source versions, observation cutoff, label/target policy, accepted rows,
exclusions and source run identity. Reports retain dataset/result fingerprints,
forecast versions, label/evaluation policy, split/fold identity, sample counts,
horizons, calibration configuration, warnings, generation timestamp and evaluator
source hash. Generation time is excluded from result fingerprints. Explicit
`--generated-at` makes repeated reports byte-identical; default generation uses UTC.
Outcome/secret keys are rejected from caller-supplied source metadata.

With a working repository environment:

```powershell
python -m app.evaluation.forecast_evaluation --run-directory path/to/completed-run `
  --horizon short_term --min-samples 100 --format json --output report.json

python -m app.evaluation.forecast_evaluation --run-directory path/to/completed-run `
  --split split.json --candidate platt --target UPSIDE --output research.json

python -m app.evaluation.forecast_evaluation --run-directory path/to/completed-run `
  --folds folds.json --output walk-forward.json
```

`--split` selects a split specification, not permission to fit on TEST. A split file
has `train`, `validation`, `test`, each with aware `start`, `end`, `labels_end`.
`--folds` reads a list of `{index, split, policy_frozen_at}` contracts. Additional
options: `--as-of`, `--bins`, `--low-sample-floor`, `--generated-at`.
The CLI refuses existing output files and outputs inside the immutable replay run.
It reads original snapshots/labels rather than trusting derived evaluation records.

## Real data limitations and production gate

The local archive still lacks sufficient long verified feature history and matured
forecast outcomes. The separate offline real-data validation artifact records the
actual archive readiness and a strict replay/evaluation result. Missing histories
produce zero admitted forecasts and INSUFFICIENT_DATA; no Yahoo/current/unverified
fallback is used to manufacture metrics. Synthetic tests establish implementation
correctness only. Neither this milestone nor a fitted research artifact establishes
predictive success, trading returns or safe production calibration.

`forecast_evaluation_real_validation.json` records the 6 October 2026 offline check:
RELIANCE and TCS each requested at 1 and 5 October, 16:00 IST. Four requests, four
`NO_BARS_AVAILABLE_AS_OF` failures, zero snapshots, zero labels, INSUFFICIENT_DATA.
Archive readiness at the check time showed recent VERIFIED_POINT_IN_TIME bars,
but they were unavailable at the requested earlier times; historical sector and
fundamental channels were unavailable. No providers or capture operations ran.
The artifact explicitly omits empty slice metrics while retaining every global
calibration bucket and all audit fields. This is a two-symbol coverage check, not a
claim about every symbol or future archive availability.

Before production calibration: verified long PIT feature/outcome archives; adequate
independent samples per horizon/version/regime; a frozen label, clustering and split
policy; backtest; out-of-sample validation; walk-forward; shadow validation; and
explicit developer approval. Production Forecast/Decision/Discovery/Technical V2/
Valuation/Fundamentals and all capture/scheduler/instrument-master logic are unchanged.

## Validation

Tests ran with repository Python 3.11.9 and its existing pinned dependencies.
Sandbox Windows Store launcher access and pytest temporary directories failed;
the authorized runs outside the sandbox used the functioning `.venv` interpreter.
The bundled Python 3.12 runtime was used only for standard-library artifact tasks.

| Requested validation | Result |
| --- | --- |
| New evaluation/calibration tests | 54 passed |
| Forecast engine/math/integration | 140 passed |
| Backtesting replay/evaluation | 69 passed |
| Discovery (all seven existing discovery test files) | 42 passed |
| Technical V2 plus technical integration | 82 passed |
| Valuation | 131 passed |
| Fundamentals engine/provider/normalizer/metrics/evidence | 39 passed |
| Historical archive/membership/sector/corporate-action/capture suites | 425 passed, 1 skipped |
| Full pytest | 2,117 passed, 1 skipped (671.37 seconds) |
| `python -m compileall app -q` | Passed |
| `git diff --check` | Passed |
| Staged diff scope | Only 11 new evaluation/test/report/artifact files; no existing production/capture file changed |
| Pyflakes on changed Python files | Unavailable: module not installed |

Core command: `python -m pytest` with `test_forecast_evaluation_calibration.py`,
all three forecast files, and both backtesting files: **263 passed**.
Domain command: all Discovery files; all five `test_technical_v2_*` files plus
`test_technical_integration.py`; all three Valuation files; five Fundamental files;
and the six historical/capture files: **719 passed, 1 skipped**. Both use
`-q --tb=short` with JUnit summaries for exact per-file counts. Full suite uses
`python -m pytest -q --tb=short`. Existing skips are reported, not counted as passes.
The full suite additionally covers Decision, remaining Fundamentals/Technical
integration and all other production regressions.

## PR safety answers

| Question | Answer |
| --- | --- |
| Production forecast weights changed | NO |
| Production probabilities automatically recalibrated | NO |
| Test data used to fit calibrator | NO |
| Current sector used for historical slices | NO |
| Unverified bars accepted for strict real evaluation | NO |
| Synthetic tests claimed as predictive proof | NO |
| Decision behavior changed | NO |
| Live trading added | NO |

Do not merge. External review required.
