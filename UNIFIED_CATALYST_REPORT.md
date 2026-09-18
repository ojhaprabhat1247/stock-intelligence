# Unified Catalyst Integration review report

Baseline: `a9a3514`. All changes are working-tree only. No commit, push, reset,
restore, checkout, dependency changes, or Decision Engine policy changes were made.

## 1. Exact files changed

- `app/analysis/market_scan_runner.py`: shared service integration, optional
  announcement provider, explicit catalyst as-of handling, fundamental-provider
  exception isolation, announcement-only mode.
- `real_market_scan.py`: enable official announcements in real scans.
- `scan_market.py`: enable official announcements in command-line scans.
- `tests/test_market_scan_fundamental_integration.py`: actual shared aggregation
  called once, fundamental analysis preserved, failed fundamentals isolated.
- `tests/test_decision_engine.py`: unified catalyst cannot bypass the risk veto.

## 2. Exact files added by this milestone

- `app/analysis/unified_catalyst.py`
- `tests/test_unified_catalyst.py`
- `validate_unified_catalysts.py`
- `UNIFIED_CATALYST_REPORT.md`
- Generated validation artifacts: `real_scan_outputs/unified/BEL.json`,
  `real_scan_outputs/unified/RELIANCE.json`, and
  `real_scan_outputs/BEL_RELIANCE_20260919_015149.json`.

Other untracked files listed below predated this milestone and were not modified.

## 3-4. Architecture before and after

Before: runner fundamental stage generated Results events and scored those alone;
the announcement validation path was separate.

After: the runner uses `UnifiedCatalystService` with Results and optional official
announcement adapters. `SourceBatch` carries provider status and provenance.
The service combines events, enforces time eligibility, resolves explicit
relationships, groups explicitly identified economic events, and invokes
`analyze_catalysts` once per analyzed stock. The resulting ONE evidence object
is passed to the existing Decision Engine. No source-level final scores are combined.

`run_market_scan` retains `use_announcements=False` by default for API compatibility;
both real CLI entry points explicitly enable it. `use_fundamentals=False` can
still run announcements. Provider/service injection remains available for tests.

## 5-6. Point-in-time rules and timestamp audit

`aggregate_catalysts` requires an aware `as_of`. Future publication/observation
times, missing verified publication time, and unsupported historical snapshots
are excluded with reasons. Publication exactly at the cutoff is eligible.
An explicit historical batch must attest `historical_replay_supported=True`;
the real live providers do NOT make that assertion.

NSE iXBRL `source_timestamp` originates from board-meeting end/approval fields,
not proven exchange publication time. The official fetcher takes the latest
timestamp across filings and selects latest revisions per period; normalized
FinancialPeriod does not retain a complete per-period publication/revision chain.
Therefore the existing Results timestamp cannot certify historical availability.

Latest Results analysis retains the existing timestamp as a documented freshness
proxy for backward compatibility. It explicitly marks publication time unverified,
records current observation time separately, leaves first-seen time unknown, and
sets historical replay unsupported. This does not invent a publication timestamp.

Passing `as_of` to the service selects strict historical mode: Results from current
history are excluded and the current announcement endpoint/latest revenue are not
used to fabricate a historical snapshot. Runner `current_time` is forwarded to
this boundary. The entire market scanner is NOT a point-in-time backtesting engine:
other fundamental/technical channels still require a historical-data project.

## 7-8. Relationships, grouping, and contradictions

`EventRelationship` defines economic identity, supersedes/cancels references and
revision status. Explicit references live under event metadata `relationship`.
No relationships are inferred from generic titles, dates, or amounts. Existing
announcement deduplication stays intact; this layer additionally handles explicit
economic identity and repeat delivery at the aggregation boundary.

Targets must exist in the time-valid set, be older, and have matching symbol
metadata. Cancellation must have negative direction. Effective correction replaces
the original vote; effective cancellation suppresses the original positive and
retains its negative replacement. Future corrections cannot erase earlier evidence.
Ambiguous revisions/groups and unresolved references are audited and not guessed.
Raw input events remain in audit metadata even when excluded from scoring.

Identical event delivery is idempotent; conflicting stable IDs are quarantined.
An explicit economic group contributes once. Repeated publication does not reset
the earliest event age. Unknown identity remains `independence=UNKNOWN`; distinct
unlinked events remain separate evidence without a statistical independence claim.
BEL's six amounts are never summed into an order book.

Contradictions continue through the existing direction/materiality/confidence/
freshness logic. Metadata labels mixed positive/negative evidence explicitly.
No new contradiction penalty or decay curve was added.

## 9. Results versus fundamental evidence reuse

Existing result adapters compare disclosed financial changes, including YoY/QoQ
and operating divergence, rather than copying the fundamental total score.
That calculation is preserved. Results metadata now declares its change-evidence
semantics and reused revenue/profit/margin/EPS inputs. Fundamental analysis is not
mutated. Consensus surprise is explicitly unavailable, not manufactured.
Statistical redundancy across channels is not claimed solved; ablation/OOS tests
must establish incremental value later.

## 10. Provider states and effective weights

Audit distinguishes CHECKED_NO_EVENTS, PROVIDER_UNAVAILABLE, EVENTS_UNUSABLE,
VALID_EVIDENCE, and DISABLED. Aggregated contradictory evidence has its own label.
An optional provider failure preserves the other source. Source audits retain
time-valid and effective event counts, classification exclusions and error types.

Decision weights are unchanged. Failure of one catalyst source introduces no
additional channel or weight; a test verifies identical remaining-catalyst
contributions for checked-empty versus failed optional announcement providers.
A missing whole catalyst has zero contribution and reduces coverage/confidence.

Existing Decision Engine normalization deliberately removes unavailable channels
from the denominator. Consequently, loss of OTHER channels can increase the
relative share of a surviving catalyst. Configured 7/8/7 percent horizon weights
are not absolute post-normalization caps. Changing that policy was NOT authorized
by this integration and was not done; this report does not claim such a hard cap.

## 11. Mixed-content filings

Results disclosures remain excluded by the existing announcement service, preventing
duplicate Results votes. A regression test covers a results filing containing an
order. It remains excluded, with `UNSUPPORTED_RESULTS_FILINGS_EXCLUDED` visible in
audit. Multi-event extraction is not solved; no fragile parser/LLM was introduced.

## 12-14. Materiality, confidence and contribution audit

Results trajectory materiality and order/revenue materiality are unchanged heuristic
scales, not statistically comparable probabilities. Metadata explicitly records
cross-source calibration false. Source-wise total and signed effective strength
are exposed, along with per-event provenance and retained/excluded IDs.

Confidence remains HEURISTIC_EVIDENCE_QUALITY; prediction_probability stays null,
including unavailable output. Novelty is unassessed; no price-reaction multiplier,
new decay policy, decision weights, confidence formula, or ML calibration was added.
Existing Decision Engine scenario-probability heuristics are outside this change.

## 15-16. Tests

- Baseline unrestricted full suite: 577 passed. The first sandbox baseline had
  576 passes and one live test failing on cache access; unrestricted rerun passed.
- Targeted catalyst/adapter/announcement/decision/runner suite: 121 passed.
- Final `python -m pytest tests -q`: 614 passed (37 additional tests).
- `git diff --check`: no whitespace errors, only existing Windows line-ending notices.

Coverage includes publication boundaries, snapshot rejection, revision/cancellation,
future correction, unresolved relationships, conflicting IDs, repeated delivery,
explicit groups, distinct unknown-identity events, provider states/failures,
mixed filings, provenance, contribution audit, missing-source weights, single
aggregation in the runner, unchanged fundamentals, and absolute risk veto.

## 17-18. Live validation

The sandbox initially reported provider unavailability. Actual unrestricted NSE
validation then succeeded using the same service used by the real runner.
After final audit-schema changes, captured live event inputs were replayed at
their original as-of time with the final aggregator. Scores/confidences matched;
artifacts now include signed and total source-contribution fields and a replay note.

BEL: 29 raw announcements, 1 result disclosure excluded, 6 announcement events plus
1 Results event. Six attachments processed and all six amounts recovered:
648, 730, 541, 847, 572, 1081 crore. Unified heuristic score 100, confidence 81.25.
No order-book total or calibrated probability is claimed.

RELIANCE: 39 raw announcements, 5 result disclosures excluded, 2 neutral announcement
events plus 1 neutral Results event. Unified score 50, confidence 21.51. Neutral
announcements did not create a bullish directional score. Providers valid in both cases.

Real full scan with Yahoo prices also ran, but analyzed zero stocks:
- BEL: blocked because it is absent from the configured symbol universe.
- RELIANCE: blocked by freshness guard; expected Sep 18 candle, received Sep 17.

Thus live official catalyst integration is verified; a successful live full
technical/risk decision for these symbols is NOT claimed. Deterministic runner and
risk-veto tests passed. No guard or symbol/sector mapping was bypassed or invented.

## 19-20. Remaining limitations and research policy

No complete historical snapshot database, revision-chain acquisition, consensus
expectation data, mixed-filing multi-event parser, inferred relationship detector,
or calibrated independence/novelty/decay/materiality model was built. Explicit
relationships are supported when supplied; current providers do not reliably supply
them. Unknown relationships therefore remain unknown. PDF failure and unknown order
values retain existing conservative classification/enrichment behavior.

Source-scale and price predictiveness require chronological unseen-data evaluation
of baseline/results-only/announcements-only/unified configurations. Passing tests
establishes integration behavior, NOT predictive advantage.

New policies are deterministic eligibility/resolution rules only: strict historical
snapshot opt-in, rejection of unproven timing, explicit relationship resolution,
and quarantine of ambiguous identities. No numerical research-policy constants
were added. Known source gaps remain visible rather than silently repaired.

## 21. Exact final git status

```text
 M app/analysis/market_scan_runner.py
 M real_market_scan.py
 M scan_market.py
 M tests/test_decision_engine.py
 M tests/test_market_scan_fundamental_integration.py
?? UNIFIED_CATALYST_REPORT.md
?? app/analysis/unified_catalyst.py
?? bel_pdf_extracted_text.txt
?? codex_9_files_audit.txt
?? dedupe_tests.txt
?? real_bel_v13_validation.txt
?? real_reliance_ann_v13_validation.txt
?? real_scan_outputs/
?? tests/test_unified_catalyst.py
?? v13_current_subsystem.txt
?? v13_final_snapshot.txt
?? validate_unified_catalysts.py
```

## 22. Manual review priorities

1. `aggregate_catalysts`: eligibility, explicit relationship and group handling.
2. `UnifiedCatalystService.analyze`: latest-versus-historical boundary, timestamp
   limitation and provider isolation.
3. Runner `_apply_fundamentals` and announcement-only branch: one aggregation,
   existing fundamental overlays preserved, current_time strictness.
4. CLI opt-in: live scans now fetch optional announcement data and attachments.
5. Tests for snapshot boundaries, conflicting revisions, unchanged source weights,
   runner call count, and risk veto.

No commit or push was performed.
