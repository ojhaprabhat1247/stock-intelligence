# NEWS INTELLIGENCE V1 implementation report

Baseline: `44bfe4b` (accepted Unified Catalyst and decision hardening).
Verdict: **READY_FOR_EXTERNAL_REVIEW**. No staging, commit, push, or trade execution.

## Scope and architecture

Implemented one provider-independent News subsystem: bounded provider batches → strict
normalization → publication/version/observation eligibility → exact security/company
identity → assertion verification → separate story and economic-event grouping →
claim-level Catalyst overlap → explicit response resolution → conservative economic
interpretation → independent horizon evidence → the existing single NEWS channel.

The authoritative master brief was recovered from the attachment referenced in the
previous specification-review task; its clarifications A–O govern this implementation.
Accepted Technical, Fundamental, Catalyst scoring, Risk, action thresholds, and fixed
weights remain authoritative. No prediction accuracy or calibrated alpha claim.

## Files

Created:

- `app/news/__init__.py`
- `app/news/models.py`
- `app/news/normalizer.py`
- `app/news/identity.py`
- `app/news/policy.py`
- `app/news/overlap.py`
- `app/news/engine.py`
- `app/news/providers.py`
- `app/news/service.py`
- `tests/test_news_intelligence.py`
- `tests/test_news_integration.py`
- `validate_news_intelligence.py`
- `news_development_validation.json` (reproducible synthetic validation output)
- `NEWS_INTELLIGENCE_V1_REPORT.md`

Modified:

- `app/analysis/decision_engine.py`: optional horizon evidence within NEWS; scalar
  compatibility; independent output identifies HORIZON_SPECIFIC instead of inventing
  an overall scalar direction; finite bounded horizon-value validation.
- `app/analysis/unified_catalyst.py`: explicit `mode` and `evaluation_time` extension.
  Legacy `as_of` remains historical. No Catalyst scoring changes.
- `app/analysis/market_scan_runner.py`: optional NewsService overlay after Catalyst
  and before Decision Engine; explicit evaluation-mode forwarding.

Existing untracked validation/debug files were preserved. Existing CLI scripts were
inspected and left unchanged: no misleading live-News CLI switch is introduced.

## Provider strategy and use

`NewsProvider` exposes `fetch(NewsQuery) -> NewsBatch`, provider identity and historical
capability. `DevelopmentNewsProvider` is explicitly **synthetic/development-only**.
It supports in-memory fixtures and bounded, explicitly labeled local JSON fixtures.
No remote News endpoint, unofficial endpoint, credential flow, scraping, paywall
bypass, article-body download, or LLM is implemented. No production News feed or
verified full security master is bundled. No live News validation is claimed.

Use an explicitly configured `IdentityRegistry` and `NewsService`, then pass
`news_service=service, evaluation_mode="LIVE"` to `run_market_scan`. When passing
`current_time` alongside News, explicit mode is required; a clock cannot silently
select replay. `HISTORICAL_REPLAY` requires a supplied time. Direct NewsService calls
accept `evaluation_time`, `mode`, and optional replay `boundary`.

Providers are trusted adapters responsible for authenticating provenance and archive
capabilities. Untrusted article prose cannot set verification or novelty in an NLP
path: there is no such path. A future remote adapter must implement and test bounded
transport itself before production use. The protocol alone cannot interrupt arbitrary
third-party blocking Python code.

## Schemas and states

Frozen typed models include NewsItem, NewsClaim, AffectedEntity, SecurityIdentity,
RetrievalAudit, NewsBatch, CatalystFact, CatalystCoverage and NewsResult.
NewsItem retains provider, publisher, title/summary, canonical URL/reference,
publication/update/revision/first-observed timestamps, trust/basis, historical-version
capability, normalized version hash, source class, story ID, provenance and claims.
Only allowlisted raw metadata (`language`, `license`, `provider_record_id`) is retained.

Aggregate quality states:
`PROVIDER_UNAVAILABLE`, `CHECKED_EMPTY`, `NO_RELEVANT_NEWS`, `ONLY_STALE`,
`ONLY_UNVERIFIED`, `ONLY_DUPLICATES`, `ONLY_CATALYST_OVERLAP`,
`MALFORMED_EVIDENCE`, `VALID_EVIDENCE`.
The scan overlay additionally exposes `SCAN_BUDGET_EXHAUSTED`.
Horizon states are `VALID_EVIDENCE` or `UNAVAILABLE`.
Mixed exclusions retain individual reason counts; an ONLY state is not assigned
merely because one matching exclusion appears among unrelated exclusion reasons.

Verification: `VERIFIED`, `UNVERIFIED`, `DISPUTED`.
Lifecycle: `ACTIVE`, `CORRECTED`, `SUPERSEDED`, `RETRACTED`.
Relationship: `NONE`, `CONFIRMS`, `DENIES`, `CORRECTS`, `SUPERSEDES`.
Source classes: `PRIMARY`, `ESTABLISHED`, `SECONDARY`, `UNKNOWN`.
Publisher class never establishes claim verification. A verified denial establishes
that the response was published, not that the underlying allegation is false.

Every normalized item remains discoverable, including unsupported, future,
unverified, overlapping, stale, and superseded records. Exclusion is separate from
visibility. Malformed records retain safe provider provenance and a fixed rejection
code, rather than copying arbitrary potentially sensitive invalid payloads into audit.

## Time and article-version policy

All accepted timestamps are timezone-aware and normalized to UTC. Missing/untrusted
publication time fails closed. Publication, update and revision must all be ≤ T;
revision/update cannot precede publication. Event dates do not substitute for these.

LIVE uses SYSTEM_OBSERVATION_TIME: first_observed_at must also exist and be ≤ T.
Replay defaults to PUBLIC_INFORMATION_TIME: a later system observation is allowed
only when the adapter certifies the exact historical version. Replay can explicitly
select SYSTEM_OBSERVATION_TIME, additionally enforcing first observation ≤ T.
These are recorded separately in audit.

Historical body/claim evidence requires `historical_version_available=True` from a
trusted adapter. Hash alone does not establish archival validity. Normalization hashes
the exact title, summary, and structured claims using SHA-256; a supplied mismatching
hash is rejected. For an item ID, the latest eligible version is selected; conflicting
content at the same version time is excluded. Current revised text cannot masquerade
as an old version based on original publication time. No historical archive is built.

Future records are filtered before version selection, grouping, age, overlap and
response resolution. Adding future records to an admitted bounded batch cannot change
past horizon evidence. Discovery audit can grow, intentionally. Provider truncation
and resource-limit changes are separately visible and are not claimed to reconstruct
news never retrieved.

Legacy Catalyst `as_of` behavior remains intact. Explicit LIVE plus an evaluation
clock retrieves permitted official announcements. Explicit replay uses accepted
Catalyst's fail-closed historical behavior (its live provider has no archive).
The News overlap bridge never upgrades that provider to historical capability.

## Identity and categories

Registry entries require exchange, security ID, canonical symbol, company ID and
provenance. Aliases are exact/casefolded; ambiguous aliases and conflicting supplied
identifiers fail closed. Substring/headline mentions do not resolve identity.
Multiple affected entities have structured roles. Parent/subsidiary propagation
requires the related company, relationship basis and relevance basis explicitly.
Synthetic BEL/RELIANCE validation identities are labeled DEV, not asserted to be a
verified security master.

All 18 taxonomy categories are representable and detectable from structured metadata
only. There is no general free-text classifier. Directionally scorable categories are
OPERATIONAL_DISRUPTION, RATING_CREDIT and CUSTOMER_SUPPLIER under the limited effects
below. OTHER supports an explicit verified no-economic-change fact. Results, orders,
capex, guidance, product, regulation, legal, governance, M&A, financing, sector, macro,
commodity/FX/rates and UNKNOWN are represented without automatic directional scoring.
The full category capability matrix is emitted in audit.

## Article duplication, economic identity and responses

Story audit uses explicit story ID, else canonical HTTPS URL, else a normalized
casefolded alphanumeric headline. URL query/fragment are removed. Story groups are
audit dimensions; they do not delete a separate structured claim in the same article.

Economic grouping requires a structured claim, stable economic-event ID and identity
basis. Equivalent event copies are counted once regardless of title, publisher or
item count. Earliest eligible publication anchors age; copying cannot refresh it.
Canonical selection is deterministic. Conflicting direction/category/materiality/
horizon/lifecycle/relationship assertions under one ID fail closed. Same-story claims
with conflicting economic IDs are excluded where the structured fact basis matches;
uncertain identity is not resolved by majority vote or fuzzy merging. Separate fact
bases within one structured article can survive independently.

Explicit response links require the same resolved target company and later publication.
Supersession/correction/confirmation replace the target rather than add its vote.
Ambiguous competing responses are excluded, as is their target. A denial neutralizes
its target and contributes no opposite vote even when its payload names an adverse
effect. Response chains and suppressed IDs remain auditable. Unverified/disputed
claims contribute zero until independently supported; repetition cannot verify them.

## Catalyst overlap and incrementality

States: CONFIRMED_OVERLAP, POSSIBLE_OVERLAP, DISTINCT_SUPPORTED, CHECK_UNAVAILABLE.
Exact economic-event ID or official-reference match against time-valid Catalyst facts
suppresses that claim. An already-present live Catalyst result can establish current
overlap through its evaluation boundary even when its original first-seen timestamp
is absent. This is suppression only, not a fabricated first-observation timestamp.
Replay still requires explicit historical validity (and observation time for system
replay). Accepted Catalyst does not certify exhaustive coverage, so the adapter never
marks its coverage complete.

No match is never DISTINCT_SUPPORTED. Distinctness requires structured identity and
explicit claim-level distinctness provenance; independent weight additionally requires
independence provenance. Otherwise contribution is zero, with POSSIBLE_OVERLAP or
CHECK_UNAVAILABLE (or INCREMENTALITY_UNRESOLVED). A single article can retain a safely
distinct claim while its official-order/result duplicate contributes zero. Free-text
mixed articles without safely separated claims do not get an inferred novelty vote.

## Exact versioned aggregation policy

Policy: `news-v1.0-structured-conservative`.

Supported effect | Direction | Useful lifetime | Permitted horizons
---|---:|---:|---
OPERATIONS_HALTED | -1 | 30 days | Short, Medium
OPERATIONS_RESUMED | +1 | 30 days | Short, Medium
CREDIT_UPGRADE | +1 | 90 days | Short, Medium, Long
CREDIT_DOWNGRADE | -1 | 90 days | Short, Medium, Long
CUSTOMER_CONTRACT_TERMINATED | -1 | 90 days | Short, Medium
VERIFIED_NO_ECONOMIC_CHANGE | 0 | 7 days | Short

Category must match effect and structured fact basis must be present. These are
economic-support heuristics, not sentiment analysis or a guarantee of price movement.
No earnings surprise, consensus, priced-in state, denominator or probability is inferred.

Materiality requires an explicit basis: SMALL=.25, MODERATE=.5, HIGH=1.0; UNKNOWN
does not score. This is bounded categorical magnitude, not a fabricated revenue ratio.
Freshness is `max(0, 1-age_days/lifetime_days)`; at/after expiry evidence is stale.
Only explicitly requested horizons within the effect's permitted horizons are used.

For unique eligible event e: `s_e = direction * materiality * freshness`.
For horizon h: `score_h = 50 + 50 * clamp(fsum(s_e for h)/4, -1, 1)`.
Four full-strength events exhaust the directional capacity; more articles cannot
increase an event's weight. Opposing independent facts cancel algebraically. No
premature rounding is used. No eligible event → unavailable, score=None, confidence=0.
An explicit verified neutral fact → available, score=50; it is not missing evidence.

Verification-origin trust caps apply to confidence only: PRIMARY=100,
ESTABLISHED=75, SECONDARY=50, UNKNOWN=0. These are declared ordinal evidence-quality
caps, not measured publisher reliability percentages. Source trust is not applied to
event scores again. Copies do not add trust; minimum asserted origin cap is used for
equivalent copies. Actual conflicting provenance may reduce confidence rather than
being falsely advertised as invariant independent confirmation.

Retrieval confidence cap is 100 only when every admitted provider reports known
coverage and fully completed nontruncated, nonfailed, non-sentiment-filtered pagination;
otherwise 50. Horizon confidence is the minimum of that cap and all effective event
trust caps. One failed provider does not erase another provider's valid evidence.
This conservative minimum is intentionally uncalibrated. Invariance applies to
redelivery/syndication of the same facts and provenance; audit counts may differ.

No claim is made that the engine knows what positive or negative stories are missing.
Query/filter, requested/completed pages, pagination, coverage knowledge, truncation,
partial failure and safe failure codes are exposed. Market-news coverage is never
claimed exhaustive. Sentiment-filtered batches cannot contribute.

## Decision Engine contract

Exactly one logical NEWS channel, with optional `horizons` mapping. Presence of that
mapping disables scalar fallback for every horizon; missing/malformed entries remain
unavailable. Legacy scalar inputs retain existing behavior and positional channel
construction remains compatible. UI prediction exposes HORIZON_SPECIFIC with the map.

Weights stay Short=.02, Medium=.02, Long=.01. Existing confidence damping and fixed
neutral anchor remain: `weight * (score-50) * confidence/100`. Missing News causes
zero deviation and no redistribution. Risk veto, upstream data BLOCK, Technical gates,
RS gates, thresholds and precision are unchanged and covered by integration/regression.

## Malformed-data safety, security and numeric limits

Deliberate validation precedes hashing, grouping, enum membership, URLs and arithmetic.
Container-valued scalar fields, invalid IDs/times, nonfinite/invalid values, invalid
collections and URLs are rejected. One malformed item cannot abort valid siblings.
Config errors remain explicit exceptions. Provider exceptions are caught only at the
adapter boundary for documented I/O/provider failures; messages are not logged.
No arbitrary-object stringification or blanket exception swallowing was introduced.

- Providers per security: 4.
- Provider items admitted per evaluation: 200; 50 items/page, at most 4 pages.
- Development fixture input: at most 1,000 in-memory items; JSON read limit 2,097,152 bytes.
- News scan overlay: at most 50 securities; 10-second admission budget checked between
  security calls; excess records get SCAN_BUDGET_EXHAUSTED. This is not hard preemption.
- Claims/item: 16; affected entities/claim: 8; horizons/claim: 3.
- General text: 8,192 characters; claim text: 1,024; entity text: 512; URL: 2,048.
- Registry: 10,000 identities, 100 aliases and 100 ambiguous aliases per identity.
- Catalyst overlap facts inspected: at most 800.
- News network requests, retries, redirects, article downloads and enrichment: **0**.
  Remote timeout/response-byte controls are not claimed for an unimplemented transport.

HTTPS article URLs are validated as references only, credentials/nonstandard ports
rejected, query/fragment stripped. No arbitrary URL fetching exists. Sensitive provider
metadata is not reflected into results. Malformed original payloads are not echoed.

## Tests and validation

Focused command:
`.\.venv\Scripts\python.exe -m pytest tests/test_news_intelligence.py tests/test_news_integration.py -q`

Final focused and full results are recorded in the completion addendum below.
The first full sandbox attempt was 873 passed/1 failed: the unchanged live Yahoo
benchmark could not open its cache database. An approved unrestricted rerun then
passed 883 tests at that checkpoint. No existing tests were removed, skipped, or
weakened. Further tests were added during self-review.

Tests cover all 17 clarification cases plus malformed-field matrices, bounds, exact
time boundaries, category support, neutral-vs-unavailable, aliases, multi-company
roles, metadata sanitization, live-only replay exclusion, legacy scalar behavior,
whole scanner LIVE/replay mode forwarding, Risk/Technical/data gates, and scan budget.

Development validation command: `.\.venv\Scripts\python.exe validate_news_intelligence.py`.
BEL/RELIANCE labels use synthetic identities and synthetic claims, not real stories.
No additional stock and no live News source were used. Output:

- BEL synthetic resumed-operations claim: Short score 56.25, confidence 50.
- RELIANCE synthetic halted-operations claim: Short score 43.75, confidence 50.
- 20 syndicated copies → one effective event in each case.
- Matching Catalyst fact → zero effective News events.
- Future article plus malformed sibling → unchanged horizon evidence.
- Tests additionally show denial yields no opposite vote, and correction/supersession
  chains leave only the last supported fact effective.

These are ingestion/semantic/integration checks. They establish neither market
prediction accuracy nor production data coverage.

## Limitations and extensions

No production News feed, archival database, broad company identity master, unrestricted
NLP, fuzzy event matcher, consensus, calibrated materiality, prediction probabilities,
priced-in model, multilingual classifier, supply-chain graph, automatic sector/macro
propagation or trade execution. Most taxonomy categories intentionally cannot score.
Archive, verification, identity, distinctness and independence provenance must be
provided by a trusted adapter; the engine cannot authenticate arbitrary strings as
external facts. Uncertain information is retained but conservative exclusion can miss
early actionable stories. Provider ordering/truncation cannot certify missing records.

Future work can add licensed/archived adapters, verified security masters, structured
interpretation rules and offline calibration without adding News channels or changing
accepted Decision Engine gates. Existing full market-scan fundamental/data paths are
not thereby certified as a complete historical backtesting system.

## Final self-review

Reviewed double counting, future/version leakage, malformed grouping, response chains,
source trust, unsafe retrieval, secret/error reflection, fixed weights, precision,
Risk and Technical gates. Fixed empty-entity malformed sibling handling, retained
positional channel compatibility, hardened horizon values, and added the live Catalyst
overlap bridge test. No unresolved blocker identified in the implemented scoped core.

Git whitespace/status and final test results follow in the completion addendum.

## Completion addendum

Final News-only command (exit 0):

```text
.\.venv\Scripts\python.exe -m pytest tests/test_news_intelligence.py tests/test_news_integration.py -q
149 passed in 4.43s
```

Final focused compatibility command (exit 0):

```text
.\.venv\Scripts\python.exe -m pytest tests/test_news_intelligence.py tests/test_news_integration.py tests/test_unified_catalyst.py tests/test_fixed_weight_scoring.py tests/test_decision_precision.py tests/test_bel_validation_regressions.py -q
365 passed in 4.47s
```

Final complete regression (approved cache/network access, exit 0):

```text
.\.venv\Scripts\python.exe -m pytest tests -q
950 passed in 9.10s
```

Baseline 801 + 149 new tests = 950. No existing tests changed, removed or skipped.
The final additional hardening normalizes invalid horizon evidence before both scoring
and serialization, including integers too large for floating-point conversion.
Development validation was regenerated after the final code changes and passed.

`git diff --check`: passed (only Git's LF/CRLF conversion notices, no whitespace errors).
No stage/commit/push. Final `git status --short`:

```text
 M app/analysis/decision_engine.py
 M app/analysis/market_scan_runner.py
 M app/analysis/unified_catalyst.py
?? NEWS_INTELLIGENCE_V1_REPORT.md
?? app/news/
?? bel_pdf_extracted_text.txt
?? codex_9_files_audit.txt
?? dedupe_tests.txt
?? manual_unified_validation.txt
?? news_development_validation.json
?? real_bel_v13_validation.txt
?? real_reliance_ann_v13_validation.txt
?? real_scan_outputs/
?? tests/test_news_integration.py
?? tests/test_news_intelligence.py
?? v13_current_subsystem.txt
?? v13_final_snapshot.txt
?? validate_news_intelligence.py
```

The debug text files and `real_scan_outputs/` above predate this milestone.
Final verdict: **READY_FOR_EXTERNAL_REVIEW**.

## External-review blocker fixes (B1–B7)

This addendum supersedes the earlier implementation descriptions where noted. Work
continued from the interrupted current worktree; no baseline reset or partial-edit
rollback was performed. At resume, B1/B2/B4 were untouched; B3/B6 had untested
validation edits; B5 had only candidate-transfer changes; B7 had partial typed-origin
wiring. All were completed and regression-tested in this pass.

Files changed in this pass: `app/news/engine.py`, `normalizer.py`, `models.py`,
`providers.py`, `service.py`; new `app/news/responses.py`; new
`tests/test_news_blocker_fixes.py`; `validate_news_intelligence.py`; regenerated
`news_development_validation.json`; this report. Existing Decision Engine, scanner,
Unified Catalyst, identity and scoring-policy files were not edited in this pass.

### B1 / B2: Eligible response graph

Removed the broad post-ambiguity fallback. A bounded iterative graph resolver receives
only time/identity/verification/lifecycle-eligible responses. The unverified-target
path is limited to explicitly UNVERIFIED, active, identity-valid targets, and cannot
rehabilitate a conflicting verified event cluster. Competing valid responses exclude
their unresolved connected component; cycles are explicitly detected and exclude the
whole connected component including dependent responses. No lexical winner is chosen.
Invalid temporal responses do not create false competition against a valid response.
Valid linear response chains retain their final effective fact.

Lifecycle checks now precede all relationship effects. RETRACTED, SUPERSEDED and
CORRECTED assertions cannot suppress targets. Updating a response to an inactive
article version restores the original's eligibility when no valid replacement remains.
An active denial still neutralizes its target without creating opposite alpha.

Exact previous reproductions after the fix:

- Two positive HIGH corrections targeting the same original: 0 effective events,
  score=None, confidence=0; original/c1/c2 retained in an explicit
  COMPETING_RESPONSE_COMPONENT. Previously two votes and score 74.98263888888889.
- Negative original plus retracted denial: original remains effective, score
  37.53472222222222, confidence=100; response excluded as INACTIVE_LIFECYCLE.
- A↔B: 0 effective events; CYCLIC_RESPONSE_COMPONENT. Tests also cover self-cycles,
  three- and eight-member cycles and a response dependent on the cycle.

### B3 / B6: Strict item-level malformed handling

All normalized text rejects surrogate code points with INVALID_UNICODE before hashing.
UTC conversion catches only representational OverflowError/ValueError and routes them
through INVALID_TIMESTAMP. No replacement characters, arbitrary stringification or
catch-all exception was added. Missing claim_id now gives CLAIM_ID_MISSING; supplied
IDs still undergo required nonempty-string validation. No placeholder ID is generated.

High/low surrogates in title, summary, URL/provenance/reference fields and claim
references, UTC underflow/overflow across all timestamp fields, missing/None/empty/
whitespace/container IDs and all-malformed batches are covered. Every original crash
reproduction with a valid sibling now retains one event at score 62.5/confidence=100.

### B4: Compatible support across duplicate records

Economic equivalence still requires agreement on category, effect, materiality,
horizons and relationship/lifecycle. Nonempty identity, fact, materiality, verification,
distinctness, independence and official-reference provenance must agree exactly within
a cluster; different assertions are not semantically guessed or blindly unioned.
Conflicts receive CONFLICTING_EVENT_PROVENANCE and no vote.

The representative is selected from members that actually carry the required support
together. Missing optional copy evidence does not erase that member's proof. If no
member supports the full qualification, complementary incomplete records cannot
manufacture it. Qualification sources are audited; earliest cluster publication still
anchors freshness; matching Catalyst evidence in any copy still suppresses the event.

Original `item_id=z` supported event plus `item_id=a` missing independence: one event,
score=62.5, confidence=100 in either input order. Multi-copy and provider-order tests
pass; full serialized results are deterministic under the tested permutations.

### B5: Bounded time-safe admission

Development provider now transfers at most 1,000 candidate records to the shared engine
boundary. This replaces its unsafe first-200 slice. The engine validates candidates,
enforces the exact LIVE/public/system replay eligibility, removes exact redeliveries,
resolves known article versions/conflicts, then deterministically admits at most 200
eligible records per provider. It refuses candidate batches larger than 1,000.

Ordering is stable by item ID, version time, content hash and canonical normalized
record. Older versions or conflicting current bodies cannot be revived by slicing.
The provider does not implement a separate, inconsistent time filter. Its page counts
describe bounded development batches, not network retrieval. Real transport remains
unimplemented.

Audit records candidate count, eligible/admitted counts, duplicate redeliveries,
exclusion count, truncation and discovery overflow. At most 200 detailed item audit
rows/provider are retained; additional excluded records are counted. Future-only
discovery overflow does not reduce evidence confidence or crowd out eligible evidence.
More than 200 eligible records remain visibly truncated and confidence-capped.

Original valid-first versus 200-future-first reproduction: both retain one event,
score=62.5. With explicitly known complete fixture coverage confidence=100; unknown
coverage remains 50. Tests cover 199/200/300 future records, LIVE and replay, 205
eligible records, exact redelivery beyond 200, version-boundary safety and the 1,000
candidate hard limit. Limits were not removed.

### B7: Typed immutable origin

DataOrigin exposes UNKNOWN, DEVELOPMENT_SYNTHETIC, FIXTURE and PRODUCTION as provenance
types, not new providers. DevelopmentNewsProvider has a read-only origin property that
always returns DEVELOPMENT_SYNTHETIC. Its frozen NewsBatch records that origin; service
wiring pins it from the provider independently of labels, raw metadata or coverage.
The local JSON loader retains the same origin.

NewsResult now stores an immutable origin tuple. Serialization derives data_origins
and production_suitable from it, overriding conflicting mutable metadata labels.
Provider audit, NewsResult, scanner news_analysis/news_evidence and Decision Engine
News metadata expose origin and production suitability. V1 adds no production provider.

Custom provider_id="feed", coverage_known=True: confidence stays 100 for testing
semantics, but origin is always DEVELOPMENT_SYNTHETIC and production_suitable=False.
Tests reject property/field assignment and verify conflicting result metadata cannot
relabel serialized evidence as production. No confidence policy was changed for origin.

### Validation and preserved policy

85 new blocker regression cases were added without changing or weakening existing tests.
Final test commands/results are recorded below after completion. The initial post-fix
complete run passed 1,035 tests; final origin-serialization hardening was followed by
another focused/compatibility/full validation cycle.

One logical News channel, weights .02/.02/.01, fixed neutral anchor, confidence policy,
four-event saturation, horizon isolation, legacy scalar input, Risk/Technical/BLOCK
gates and numerical precision remain unchanged. No category expansion, remote News
provider, arbitrary article fetching or prediction-accuracy claim.

Synthetic BEL/RELIANCE validation continues to produce Short 56.25/43.75 with confidence
50, one event from 20 copies, zero events under confirmed overlap and future/malformed
sibling invariance. Validation now additionally asserts typed synthetic provenance.

Remaining limitations: exact provenance equality is conservative; admission is bounded
and cannot claim exhaustive news coverage; discovery details beyond the cap are counted
rather than individually serialized; the 10-second scan budget is admission-based,
not preemptive; no real News provider/archive or calibrated alpha is supplied.

### Final blocker-fix results

Focused, exit 0:

```text
.\.venv\Scripts\python.exe -m pytest tests/test_news_intelligence.py tests/test_news_integration.py tests/test_news_blocker_fixes.py -q
234 passed in 6.42s
```

Expanded compatibility, exit 0:

```text
.\.venv\Scripts\python.exe -m pytest tests/test_news_intelligence.py tests/test_news_integration.py tests/test_news_blocker_fixes.py tests/test_unified_catalyst.py tests/test_decision_engine.py tests/test_fixed_weight_scoring.py tests/test_decision_precision.py tests/test_market_scan_runner.py tests/test_market_scan_fundamental_integration.py tests/test_bel_validation_regressions.py tests/test_order_intelligence_v12.py tests/test_order_attachment_enrichment_v13.py -q
503 passed in 8.26s
```

Complete suite, exit 0, with the previously required approved benchmark cache/network access:

```text
.\.venv\Scripts\python.exe -m pytest tests -q
1035 passed in 10.40s
```

Previous milestone 950 + 85 new regressions = 1,035. No existing test removed or weakened.
Final synthetic validation command `.\.venv\Scripts\python.exe validate_news_intelligence.py`
passed after the final serialization changes. This was not live News validation.

Final self-review reproduced every original B1–B7 failure and the A↔B cycle against
the fixed implementation. No unresolved blocker identified in this scoped fix.
No Decision Engine weight, other-channel policy, category or provider-scope changes.
`git diff --check` passed; Git emitted only LF/CRLF notices. Nothing staged/committed/pushed.

Final `git status --short`:

```text
 M app/analysis/decision_engine.py
 M app/analysis/market_scan_runner.py
 M app/analysis/unified_catalyst.py
?? NEWS_INTELLIGENCE_V1_REPORT.md
?? app/news/
?? bel_pdf_extracted_text.txt
?? codex_9_files_audit.txt
?? dedupe_tests.txt
?? manual_unified_validation.txt
?? news_development_validation.json
?? real_bel_v13_validation.txt
?? real_reliance_ann_v13_validation.txt
?? real_scan_outputs/
?? tests/test_news_blocker_fixes.py
?? tests/test_news_integration.py
?? tests/test_news_intelligence.py
?? v13_current_subsystem.txt
?? v13_final_snapshot.txt
?? validate_news_intelligence.py
```

Final `git diff --stat` (tracked files only; untracked News files are excluded):

```text
 app/analysis/decision_engine.py    | 42 +++++++++++++++++++++++++++++++++++++-
 app/analysis/market_scan_runner.py | 33 ++++++++++++++++++++++++------
 app/analysis/unified_catalyst.py   | 17 ++++++++++++---
 3 files changed, 82 insertions(+), 10 deletions(-)
```

These tracked integration changes were already present before the blocker-fix pass.
Final blocker-fix verdict: **READY_FOR_EXTERNAL_REVIEW**.
