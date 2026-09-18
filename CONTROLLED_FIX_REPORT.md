# Controlled fixed-weight and enrichment hardening report

## Final minimal blocker-fix addendum

The earlier validation counts and rounded numeric examples below describe the
preceding snapshot. The final blocker fix keeps horizon score/confidence/coverage
and main score/confidence unrounded through action evaluation. Existing display
fields remain rounded; the existing horizon audit exposes internal values.
Stable summation and the algebraically equivalent confidence expression
`sum(weight * confidence) / total_configured_weight` avoid unnecessary numerical
loss at exact boundaries. No weights, thresholds, or fixed-weight policy changed.

Reproduction: internal Short/main 61.996 displays 62.00 but returns
WAIT_FOR_PULLBACK; exact 62.000 returns BUY_READY with otherwise identical valid
inputs. Boundary tests also cover main 60/55/45, medium 50, Short WAIT 55,
confidence 50, coverage 55, Market RS 55, Sector RS 50, and fundamental/cash-flow
caution 35/30, below/at/above each threshold.

Unified grouping now rejects unsafe metadata per event with source provenance.
Monetary event_value accepts None or nonnegative finite int/float (not bool or
numeric strings). Optional symbol and relationship identifiers/status accept
None or nonempty strings; event IDs remain required strings. Malformed grouping
or relationships are excluded explicitly, without coercion or broad exception
swallowing. Valid A + dict-valued B + valid C retains A/C and excludes B as
MALFORMED_GROUPING_METADATA; aggregation remains available.

Final validation: 250 targeted tests passed; 801 full tests passed using the
project virtual environment. The sandbox's external benchmark cache failure was
resolved by rerunning with approved access, without modifying or skipping tests.
Live BEL/RELIANCE validation likewise passed with approved network access:
BEL retained 648, 730, 541, 847, 572, 1081 crore (six successful enrichments);
RELIANCE excluded five result filings and retained two neutral announcement
events. These are ingestion/regression checks, not predictive validation.

This pass changes only decision_engine.py, unified_catalyst.py, the fixed-weight
and unified tests, adds test_decision_precision.py, and updates this addendum.
The live validator refreshes real_scan_outputs/unified/BEL.json and RELIANCE.json.
Existing architecture and previously documented non-blocking limitations remain.
No commit or push.

No commit or push. Safe baseline remains `a9a3514`. The preceding uncommitted
Unified Catalyst integration has been preserved. This report supersedes its
weight-normalization and automatic PDF-enrichment descriptions.

## 1. Files changed and added

Changed in this controlled fix:

- `app/analysis/decision_engine.py`: fixed-weight horizon/main direction, explicit
  observed confidence, contribution audits, versioned policy.
- `app/analysis/market_scan_runner.py`: broad PDF enrichment off by default,
  explicit single-stock deep opt-in.
- `app/catalysts/announcement_service.py`: exact-record pre-enrichment dedupe and
  duplicate-count audit. New dataclass field appended to preserve positional compatibility.
- `app/catalysts/attachment_fetcher.py`: bounded manual redirects with validation
  before every request.
- `real_market_scan.py`: `--deep-attachments` opt-in, default off.
- `scan_market.py`: explicitly lightweight discovery mode.
- `tests/test_decision_engine.py`: assert intentionally updated policy version.
- `tests/test_unified_catalyst.py`: replace the old renormalization expectation
  with the authorized fixed-weight mathematical expectation; retain coverage and
  unavailable-channel checks.

Added:

- `tests/test_fixed_weight_scoring.py`
- `tests/test_controlled_enrichment.py`
- `CONTROLLED_FIX_REPORT.md`
- `real_scan_outputs/fixed_weight_audit.json`
- `real_scan_outputs/BEL_RELIANCE_20260919_022508.json`

Refreshed live artifacts:
`real_scan_outputs/unified/BEL.json` and `real_scan_outputs/unified/RELIANCE.json`.
Other existing untracked files and earlier integration changes were preserved.

## 2-3. Old and new horizon formulas

For available channels A, configured weights w (sum 1), score s and confidence c:

```
effective_i = 50 + (s_i - 50) * c_i / 100

OLD H = sum_A(w_i * effective_i) / sum_A(w_i)
NEW H = 50 + sum_A(w_i * (effective_i - 50))
```

No scoring weight is redistributed. Catalyst raw-score coefficient is
`w_catalyst * c_catalyst / 100`, bounded by 0.07/0.08/0.07. The same property
holds for every other channel. The configured channel and main-horizon weight
dictionaries were compared directly against the baseline and are identical.

## 4-5. Unknown status, confidence and coverage

Unavailable channels retain unavailable state, null effective score, zero
directional contribution and zero coverage contribution. They do not become
verified neutral evidence. If all positive-weight evidence is absent, horizon
score remains null rather than pretending to have a verified neutral forecast.

```
coverage = 100 * sum_A(w_i) / sum_all(w_i)
observed_evidence_confidence = sum_A(w_i*c_i) / sum_A(w_i)
existing confidence = observed_evidence_confidence * coverage / 100
```

The existing confidence field remains coverage-adjusted to preserve action-gate
semantics. New observed_evidence_confidence exposes source quality separately.
Thus 100-quality evidence covering 7 percent of weight has observed confidence
100, coverage 7, and actionable forecast confidence 7, not 100.

Channel audits expose configured weight, availability, state, raw score,
confidence, effective score, signed directional contribution, coverage
contribution and raw-score coefficient. Contributions now mean deviations from
50, not old weighted absolute scores; reviewers/UI consumers must note this change.

## 6. Action eligibility and risk

Existing BUY_READY thresholds and critical evidence gates are unchanged:
bullish available Technical, Market RS >=55, Sector RS >=50, valid risk,
upstream qualified, short score >=62, short coverage >=55, main score >=60,
main confidence >=50, and medium score >=50. Data-quality and risk gates retain
their precedence. No all-fundamentals-mandatory rule or new public state was added.

Incomplete promising candidates can remain WATCH or WAIT_FOR_BREAKOUT/PULLBACK.
Risk veto still returns NO_VALID_SETUP (or an earlier data gate can BLOCK).
Unknown fundamentals may score higher than actual negative fundamentals, because
unknown evidence has no known negative contribution. This is distinct from
borrowing weights and is not prohibited. The fix does not claim every possible
loss of adverse evidence must monotonically reduce an actionable state.

## 7. Main-horizon aggregation

With alpha = 0.45/0.35/0.20 and horizon confidence C:

```
OLD Main = sum(alpha_h * C_h/100 * H_h) / sum(alpha_h * C_h/100)
NEW Main = 50 + sum(alpha_h * C_h/100 * (H_h - 50))
```

The previous confidence damping remains; denominator redistribution is removed.
The horizon coefficient is alpha*C/100, never greater than alpha. Main confidence
remains sum(alpha*C), since alpha sums to one. Null/zero-confidence horizons do
not borrow or donate weight; with no reliable horizon the main score is null.
This retains an additional conservative confidence/coverage attenuation at the
main layer. It is explicit policy, not statistical calibration.

Main audit exposes configured horizon weight, availability, score, confidence,
effective coefficient and directional contribution. No calibrated probabilities
were introduced; existing scenario-probability heuristics were not recalibrated.

## 8. Configured versus effective Catalyst coefficients

At Catalyst confidence 100 (lower confidence reduces these proportionally):

| Availability scenario | Old ST / MT / LT | New ST / MT / LT |
| --- | --- | --- |
| All | 7% / 8% / 7% | 7% / 8% / 7% |
| Quality, Trajectory, Cash Flow missing | 7.865% / 11.765% / 16.279% | 7% / 8% / 7% |
| Technical, Market RS, Sector RS, Leadership missing | 35% / 18.182% / 9.333% | 7% / 8% / 7% |
| Only Catalyst | 100% / 100% / 100% | 7% / 8% / 7% |

Coefficients refer to the unrounded scoring formulas; public scores retain
existing two-decimal rounding. Tests account for output quantization.

## 9. Exact controlled before/after case

Inputs: Catalyst=100; three fundamental channels=40; all other channels=60;
available confidence=100, bullish Technical, valid risk, upstream QUALIFIED.
The numerical audit loaded baseline Decision Engine source directly from Git in
memory and compared actual old/new functions; no checkout or reset was used.

| Case | ST / MT / LT | Main | Main confidence | Decision |
| --- | --- | ---: | ---: | --- |
| Before, all evidence | 60.60 / 56.80 / 51.40 | 57.43 | 100 | WAIT_FOR_PULLBACK |
| After, all evidence | 60.60 / 56.80 / 51.40 | 57.43 | 100 | WAIT_FOR_PULLBACK |
| Before, fundamentals missing | 63.15 / 64.71 / 66.51 | 64.06 | 72.45 | BUY_READY |
| After, fundamentals missing | 61.70 / 60.00 / 57.10 | 57.68 | 72.45 | WAIT_FOR_PULLBACK |
| Before, only Catalyst | 100 / 100 / 100 | 100 | 7.35 | WATCH |
| After, only Catalyst | 53.50 / 54.00 / 53.50 | 50.27 | 7.35 | WATCH |

Only-Catalyst main is derived, not hardcoded:
`50 + .45*.07*3.5 + .35*.08*4 + .20*.07*3.5 = 50.27125`.
Full numbers and coefficient scenarios are in `real_scan_outputs/fixed_weight_audit.json`.

## 10. Discovery and recall

No blanket incomplete-data rejection was introduced. Tests cover missing Technical/
RS remaining discoverable, strong core evidence with Catalyst/News/Valuation absent
still reaching BUY_READY, and risk veto remaining absolute. Fixed scoring will change
the distribution of actionable scores; actual precision/recall impact is unmeasured.
Existing gates were preserved rather than tuned to BEL, RELIANCE, or these examples.

## 11-12. Broad versus deep enrichment

Before: both scanning CLIs enabled announcements, which automatically enabled PDF
enrichment in the runner across analyzed records, including rejected ones.

After: broad discovery still uses official announcement metadata and classification,
but the standard runner defaults `deep_attachments=False`. `scan_market.py` is
explicitly lightweight. `real_market_scan.py` requires `--deep-attachments` for PDF
work, and deep mode with more than one stock is rejected before market-data fetching.

Stage 2 is an explicit selected-stock/manual deep run, not an automatic shortlist
scheduler. `validate_unified_catalysts.py BEL RELIANCE` remains explicitly deep and
can intentionally validate multiple named symbols. No broad-scan attachment budget
is necessary in the default path because it performs zero attachment enrichments.
Manual deep runs still have per-document limits, not a total multi-symbol byte/time
budget. Injected custom service configurations remain the caller's responsibility.

Identical normalized records (identity, exchange, time, text, URL, category) are
deduplicated before enrichment. Similar titles, changed URLs/content and distinct
references/dates are not collapsed early. Deeper deduplication still runs afterward.
A six-event repeated-input test proves one enrichment per distinct BEL-style event.

## 13. Redirect hardening

Automatic redirects are disabled. Each target is checked for HTTPS and exact trusted
hostname before requesting it. Relative trusted redirects work. Untrusted targets,
loops, missing Location and excessive redirects fail closed. Responses are closed.
New limit: at most three redirects (four total HTTP requests).

Original timeout, declared/streamed size cap, MIME/PDF signature, SHA256/cache,
encrypted/no-text handling, page/text bounds and amount extraction remain intact.
No credentials, provider auth, OCR or PDF parser behavior changed.

## 14-17. Verification

- Focused Decision/Unified/Announcement/Runner/Security suites: 225 passed.
- Final full suite: 704 passed (614 preceding milestone + 90 new tests).
- `git diff --check`: clean apart from Windows line-ending notices.
- Old tests adjusted only for intentional version/formula changes; no behavioral
  regression tests were deleted or weakened.

Explicit official deep run succeeded for both symbols:

- BEL: 29 raw announcements; one result disclosure excluded; six distinct order
  events plus one Results event; 6/6 PDF values recovered: 648, 730, 541, 847, 572,
  1081 crore. Catalyst-only score 100/confidence 81.25 remains unchanged because
  the Catalyst engine itself was NOT modified. No order-book sum claim.
- RELIANCE: 39 raw announcements; five result disclosures excluded; two neutral
  announcement events plus one neutral Results event. Catalyst-only score 50,
  confidence 21.51. Provider state/provenance preserved.

Real broad scan also ran with default lightweight configuration. BEL was BLOCKED
because it is absent from the symbol universe; RELIANCE was BLOCKED because Yahoo
ended Sep 17 instead of required Sep 18. No freshness/universe guard was bypassed.
Thus successful live technical/actionable predictions are not claimed.

## 18-19. Limitations and constants

Point-in-time history, inferred relationship identity, mixed results-plus-order
extraction, statistical independence, novelty and calibrated prediction remain the
previous milestone's documented limitations. No Discovery V2 or ML work was added.
Fixed-weight scores and changed contribution semantics require downstream UI review.
Observed confidence and coverage-adjusted confidence must not be conflated.

New policy ID: `policy-v2.1-fixed-weights`. Numerical score anchor 50 is explicitly
user-authorized. Only new operational bound is `MAX_REDIRECTS=3`. Configured channel
and horizon weights, scoring of all source channels, materiality, risk and action
thresholds remain unchanged. No arbitrary bearish penalty was introduced.

## 20. Exact final git status

```text
 M app/analysis/decision_engine.py
 M app/analysis/market_scan_runner.py
 M app/catalysts/announcement_service.py
 M app/catalysts/attachment_fetcher.py
 M real_market_scan.py
 M scan_market.py
 M tests/test_decision_engine.py
 M tests/test_market_scan_fundamental_integration.py
?? CONTROLLED_FIX_REPORT.md
?? UNIFIED_CATALYST_REPORT.md
?? app/analysis/unified_catalyst.py
?? bel_pdf_extracted_text.txt
?? codex_9_files_audit.txt
?? dedupe_tests.txt
?? manual_unified_validation.txt
?? real_bel_v13_validation.txt
?? real_reliance_ann_v13_validation.txt
?? real_scan_outputs/
?? tests/test_controlled_enrichment.py
?? tests/test_fixed_weight_scoring.py
?? tests/test_unified_catalyst.py
?? v13_current_subsystem.txt
?? v13_final_snapshot.txt
?? validate_unified_catalysts.py
```

## 21. Manual review priorities

1. Decision Engine `_build_horizon_forecast`, `_main_intelligence_score`, and
   the new horizon/channel audits: inspect fixed coefficients and contribution semantics.
2. Runner deep flag and CLI option: confirm lightweight discovery/manual stage-2 behavior.
3. Attachment fetcher's redirect loop: inspect validation-before-request and resource closure.
4. Announcement pre-enrichment identity key: conservative identical-record elimination only.
5. Formula-derived coefficient tests and original WAIT-to-BUY regression case.

This is correctness, uncertainty separation, auditability and scalability hardening.
It is not evidence of improved predictive accuracy. Chronological point-in-time
OOS/walk-forward/paper validation remains necessary. No commit or push performed.
