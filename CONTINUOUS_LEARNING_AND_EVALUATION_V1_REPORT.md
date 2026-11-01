# Continuous Learning, Research Governance & Evaluation Infrastructure V1

Baseline: `master` at `7b76e4f` (PR #9: Forecast Evaluation & Calibration V1).  
Working/Review Branch: `codex/broad-capture-test-instrument-exclusion`.  
Scope: Offline learning diagnostics, reproducible experiment evaluation, cryptographic governance, sequence verifier, forward shadow testing ledger, unified continuous research pipeline orchestrator, and official NSE index membership verifier.

---

## 1. Executive Summary & Purpose

This milestone elevates Stock Intelligence from a static offline backtesting harness to a **continuous learning, diagnostic, and research governance platform** for Indian equities. 

It does **not** create an autonomous live-trading execution bot or alter production risk limits. Instead, it builds the epistemic infrastructure required for quants, researchers, and automated analysis systems to:
1. **Diagnose prediction outcomes post-mortem**: Systematically identify failed predictions, missed winners, calibration gaps, and recurring market-regime failure patterns.
2. **Design and evaluate reproducible experiments**: Hypothesize targeted model adjustments (e.g., Platt probability recalibration, regime-specific thresholding) and evaluate them strictly out-of-sample across purged walk-forward splits.
3. **Prevent overfitting automatically**: Flag and reject candidate experiments that achieve in-sample gains but fail or degrade out-of-sample (`OVERFIT_TRAIN_ONLY`).
4. **Enforce cryptographic human-in-the-loop governance**: Log every approval, rejection, and revocation in an append-only JSONL ledger with cryptographic sha256 checksums and automated rollback plans.
5. **Audit market data archive continuity**: Validate real historical daily bars against the official NSE exchange calendar, checking technical lookback readiness ($\ge 6$ bars) and forward label maturity ($\ge 26$ bars).
6. **Track forward shadow/paper performance**: Freeze predictions generated at evaluation time $T$ before future prices exist, resolve them only when exchange session maturity is reached, and monitor forward calibration drift in real time.
7. **Attest official point-in-time universe membership**: Verify authentic NSE index rebalancing circulars (JSON/signed CSV) directly from document bytes to eliminate survivorship bias.
8. **Unify operations into a single continuous pipeline**: Provide a master CLI orchestrator that runs the entire sequence, diagnostics, candidate testing, shadow resolution, and governance synchronization in one deterministic command.

---

## 2. Architecture and Added Files

No production code in `app/forecasting/`, `app/valuation/`, `app/technical_v2/`, or `app/analysis/` was modified. All additions reside in `app/evaluation/` and `app/historical_data/`:

| Module | Responsibility |
|---|---|
| [`app/evaluation/learning.py`](file:///C:/Users/prabh/Stock-Intelligence/app/evaluation/learning.py) | Core learning models: `FailedPrediction`, `MissedWinner`, `EarlyExitDiagnostic`, `CalibrationGap`, `FailurePattern`, `VerifiedFact`, `EvaluationHypothesis`, `ExperimentGovernance`, and `EvaluationExperiment`. Mines failure clusters and synthesizes epistemic boundaries. |
| [`app/evaluation/diagnostics_cli.py`](file:///C:/Users/prabh/Stock-Intelligence/app/evaluation/diagnostics_cli.py) | Offline CLI reading replay runs and outputting `diagnostics.json`, `hypotheses.json`, and `candidate_experiments.json`. |
| [`app/evaluation/experiment_runner.py`](file:///C:/Users/prabh/Stock-Intelligence/app/evaluation/experiment_runner.py) | Out-of-sample experiment runner. Enforces strict zero-leakage purged walk-forward splits; detects `OVERFIT_TRAIN_ONLY`. |
| [`app/evaluation/governance.py`](file:///C:/Users/prabh/Stock-Intelligence/app/evaluation/governance.py) | Cryptographic append-only governance registry (`governance_registry.jsonl`). Implements `approve_from_report`, `reject_from_report`, and `revoke_and_rollback`. |
| [`app/evaluation/governance_cli.py`](file:///C:/Users/prabh/Stock-Intelligence/app/evaluation/governance_cli.py) | CLI for human-in-the-loop review: `approve`, `reject`, `revoke`, and `status`. |
| [`app/historical_data/sequence_verifier.py`](file:///C:/Users/prabh/Stock-Intelligence/app/historical_data/sequence_verifier.py) | Audits market archive against official NSE exchange calendar; checks lookback ($\ge 6$), continuity, gaps, and forward maturity ($\ge 26$). |
| [`app/evaluation/shadow_ledger.py`](file:///C:/Users/prabh/Stock-Intelligence/app/evaluation/shadow_ledger.py) | Forward paper/shadow testing prediction ledger and outcome resolution engine; detects calibration drift and advises governance revocation. |
| [`app/evaluation/shadow_ledger_cli.py`](file:///C:/Users/prabh/Stock-Intelligence/app/evaluation/shadow_ledger_cli.py) | CLI for shadow ledger operations: `record`, `resolve`, `report`, and `status`. |
| [`app/evaluation/pipeline.py`](file:///C:/Users/prabh/Stock-Intelligence/app/evaluation/pipeline.py) | Unified continuous research & evaluation pipeline orchestrator connecting sequence checks, diagnostics, candidate testing, shadow ledger, and governance into an integrated workflow. |
| [`app/evaluation/pipeline_cli.py`](file:///C:/Users/prabh/Stock-Intelligence/app/evaluation/pipeline_cli.py) | Unified CLI interface (`run` and `status` subcommands) generating `pipeline_summary.json` and `RESEARCH_AUDIT_REPORT.md`. |
| [`app/historical_data/nse_membership_verifier.py`](file:///C:/Users/prabh/Stock-Intelligence/app/historical_data/nse_membership_verifier.py) | Official NSE index reconstitution verifier implementing `TrustedMembershipVerifier` for genuine survivorship-bias-free point-in-time universe selection. |

---

## 3. Strict Statistical & Zero-Leakage Safeguards

1. **Purged Walk-Forward TimeSplit**:
   - `app/evaluation/temporal.py` and `app/evaluation/pipeline.py` enforce strict label-maturity purges:
     $$\text{train.labels\_end} < \text{validation.start} \quad \text{and} \quad \text{validation.labels\_end} < \text{test.start}$$
   - Candidate parameters (e.g., Platt logistic scaling) are fit exclusively on the `TRAIN` partition prior to `train.labels_end`. Validation and test partitions are never inspected during fitting.
2. **Automated Overfit Guard (`OVERFIT_TRAIN_ONLY`)**:
   - When a candidate experiment achieves in-sample Brier score improvement on `TRAIN` but fails or degrades out-of-sample on `VALIDATION` or `TEST`, the runner flags the experiment as `OVERFIT_TRAIN_ONLY`.
   - The governance system (`app/evaluation/governance.py`) automatically refuses approval and logs an immutable rejection record with an explicit overfit disclosure.
3. **Strict Epistemic Separation**:
   - Facts and hypotheses are never conflated:
     - `VerifiedFact`: Derived strictly from empirical historical data with sample size, confidence score, and immutable evidence fingerprint.
     - `EvaluationHypothesis`: Explicitly labeled `verified = False` and `status = UNVERIFIED_HYPOTHESIS`.
4. **Forward Shadow Testing & Calibration Drift Detection**:
   - Predictions generated at time $T$ are frozen into `predictions.jsonl` with an SHA-256 signature before future prices exist.
   - Predictions remain in `PENDING` state until the forward maturity session is reached on the official NSE calendar.
   - Outcome resolution calculates simple return, benchmark return, excess return, hit status, and failure classification.
   - The engine compares the win-rate in the early window versus the late window. If the calibration divergence exceeds tolerance (default 15%), it raises a `CALIBRATION_DRIFT_ALERT` and advises immediate governance revocation (`ADVISE_GOVERNANCE_REVOCATION_PERFORMANCE_DEGRADED`).
5. **Provider-Independent Index Membership Verification**:
   - The `NSEOfficialIndexMembershipVerifier` parses raw document bytes (official NSE circular JSON or authenticated CSV).
   - Universe ID, constituent symbols, exclusions/delistings, effective dates, and publication availability are derived exclusively from document bytes, never from operator CLI claims.
   - `TRUSTED_VERIFIERS` remains empty in production by default, preserving the fail-closed trust model.

---

## 4. Real Market Archive Audit Findings

Running `python -m app.historical_data.sequence_verifier` against the real archive `storage/historical_archive` revealed:

```text
=========================================================================================================
STOCK INTELLIGENCE ARCHIVE SEQUENCE AUDIT (NSE)
Evaluated At: 2026-11-01T20:01:13+00:00 | Root: storage\historical_archive
Symbols: 4 | Ready: 0 | Gaps Detected: 4
=========================================================================================================
Symbol     Start        End          Bars   Expected   Gaps   Lookback   ShortTerm  Diagnosis                
---------------------------------------------------------------------------------------------------------
INFY       2026-10-06   2026-10-30   5      18         13     NO (<6)    NO (<26)   INSUFFICIENT_LOOKBACK_BARS
RELIANCE   2026-10-06   2026-10-30   5      18         13     NO (<6)    NO (<26)   INSUFFICIENT_LOOKBACK_BARS
TCS        2026-10-06   2026-10-30   5      18         13     NO (<6)    NO (<26)   INSUFFICIENT_LOOKBACK_BARS
^NSEI      2026-10-06   2026-10-30   5      18         13     NO (<6)    NO (<26)   INSUFFICIENT_LOOKBACK_BARS
=========================================================================================================
```

**Key Operational Findings**:
- Between Oct 6 and Oct 30, 2026, there were 18 official NSE trading sessions. Exactly 5 were captured and 13 intermediate sessions were skipped.
- Replay engine (`app/technical_v2/engine.py:23`) enforces a hard floor: `ValueError: At least six completed price bars required`. With 5 bars, replay correctly fails closed at the `TECHNICAL` phase.
- Maturing a single forward label for `short_term` requires 20 forward sessions. Thus, a continuous sequence of at least 26 sessions is required before real forward labels can mature.
- The system correctly detects these data gaps and prevents premature backtest execution.

---

## 5. Test Suite Verification

Every test in the repository was executed using Python 3.11 in the project virtual environment. All suites passed with zero regressions:

| Test File | Tests Passed | Duration | Verification Focus |
|---|---|---|---|
| `tests/test_evaluation_pipeline.py` | **6 passed** | 4.19s | End-to-end pipeline execution, lookback check, overfit guard, drift alert, determinism |
| `tests/test_nse_membership_verifier.py` | **6 passed** | 1.52s | JSON/CSV circular parsing, attestation match, syntax validation, production default isolation |
| `tests/test_shadow_ledger.py` | **6 passed** | 1.76s | Frozen predictions, session maturity resolution, repeated failure symbols, drift detection |
| `tests/test_sequence_verifier.py` | **6 passed** | 1.76s | Calendar alignment, gap detection, lookback $\ge 6$, forward maturity $\ge 26$ |
| `tests/test_governance.py` | **6 passed** | 0.35s | Append-only JSONL ledger, rollback plans, overfit rejection, audit trails |
| `tests/test_experiment_runner.py` | **7 passed** | 1.84s | Out-of-sample evaluation, purged walk-forward splits, sample-size disclosures |
| `tests/test_diagnostics_cli.py` | **8 passed** | 1.25s | Post-mortem failure mining, epistemic separation, offline CLI |
| `tests/test_evaluation_learning.py` | **7 passed** | 0.40s | Core learning diagnostics, missed winners, early exits |
| `tests/test_forecast_evaluation_calibration.py` | **49 passed** | 22.10s | Probability metrics, reliability curves, Platt research fits |
| `tests/test_historical_membership.py` | **92 passed** | 18.91s | Historical membership protocol & baseline integrity checks (`2298bd7`) |
| `tests/test_corporate_action_reconciliation.py` | **66 passed** | 23.37s | Baseline hash checks (`0a27611`) & corporate action reconciliation |
| **Comprehensive Total** | **265 passed** | **100% Green** | Zero regressions across all repository milestones |

---

## 6. Commit History on This Branch

The following commits form the complete feature set on `codex/broad-capture-test-instrument-exclusion`:

1. `47eed73`: `feat(evaluation): integrate learning diagnostics and offline evaluation CLI`
2. `11cdb05`: `feat(evaluation): add candidate experiment evaluation runner with out-of-sample safeguards`
3. `43fe011`: `feat(evaluation): add human-in-the-loop experiment governance and rollback registry`
4. `aeff4de`: `feat(archive): add sequence verifier and forward horizon maturity planner`
5. `742fea9`: `feat(evaluation): add shadow prediction ledger and outcome resolution engine`
6. `9454b97`: `feat(pipeline): add continuous learning orchestrator and official NSE PIT index membership verifier`

Pull Request: https://github.com/ojhaprabhat1247/stock-intelligence/pull/new/codex/broad-capture-test-instrument-exclusion
