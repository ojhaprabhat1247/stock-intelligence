# Corporate Action Reconciliation V1

Baseline: `master` @ `0a27611` (after PR #4). Scope: a point-in-time, fail-closed path for
corporate-action evidence, trusted attestation, share-count reconciliation and status reporting
for historical research and backtesting. No production scoring, forecasting, valuation, discovery,
technical, decision, membership or daily-capture logic changed. No live trading.

## Files

| File | Change |
|---|---|
| `app/historical_data/corporate_action_evidence.py` | New: evidence contract, trusted verifier/attestation boundary, `decide`, revision planning, price-basis reconciliation |
| `app/historical_data/corporate_action_ingest.py` | New: generic CSV/JSON ingest CLI (claims only) and `--reconcile-symbol` |
| `app/historical_data/corporate_action_status.py` | New: read-only coverage/reconciliation status CLI |
| `app/historical_data/corporate_actions.py` | `CorporateActionLedger` made revision-aware (same factor rule) |
| `app/historical_data/backtesting_adapter.py` | `archive_status` corporate-action channel now delegates to `CorporateActionLedger.adjustment_factor` |
| `tests/test_corporate_action_reconciliation.py` | New: 66 tests |

`models.py`, `validation.py`, `ingestion.py`, `store.py`, `market_archive.py`, `universe_archive.py`,
`app/backtesting` and `app/data` are byte-identical to `0a27611` (asserted by tests). No second
archive: actions are ordinary `CorporateActionEvent` records in the existing append-only `ArchiveStore`.

## Action model

The existing `CorporateActionEvent` is reused unchanged. Four truths stay separate:

| Truth | Where |
|---|---|
| Announcement / public availability | `announced_at`, `observed_at`, `available_at` |
| Ex / effective date | `ex_date` (`record_date`, `details.payment_date`) |
| Terms | `ratio_from` -> `ratio_to` shares, `cash_amount`, `currency`, `details.rights_price` |
| Reconciliation | `reconciliation_status` (`UNRECONCILED` / `VERIFIED_RECONCILIATION`), `reconciliation_source`, `details.reconciliation` |

Because `RECONCILIATION_STATES` in the protected `models.py` only has `UNRECONCILED` and
`VERIFIED_RECONCILIATION`, the finer evidence state lives in `details_json.evidence_state`:

| `evidence_state` | Meaning | Replay-eligible | Can enter factor |
|---|---|---|---|
| `UNVERIFIED` | Claims only (generic file, failed attestation) | No (no clocks) | No |
| `CURRENT_ONLY_UNVERIFIED` | Current provider snapshot (e.g. Yahoo) | No (no clocks) | No |
| `VERIFIED_ANNOUNCEMENT` | Trusted publication proof; ex date or terms not proven | Yes (visible) | No |
| `VERIFIED_TERMS` | Publication, ex date and terms attested | Yes | No (needs reconciliation) |
| `VERIFIED_RECONCILIATION` | Separate revision: terms agree with verified bars | Yes, from its own availability | Yes (SPLIT/BONUS only) |
| `CANCELLED` | Verified cancellation revision | Yes, from its availability | Removes the action |

`SUPERSEDED` is derived at replay time: `ResolvedAction.superseded` lists earlier revisions replaced
by the revision known at T. `CONFLICT` is an ingest outcome; conflicting records are never stored.

Action types: `SPLIT`, `BONUS`, `DIVIDEND`, `RIGHTS` supported explicitly; existing `MERGER` and
`DEMERGER` are preserved and stored, with no reconciliation logic (`adjustment_support: UNSUPPORTED_V1`).
Ratios are always old -> new shares; `bonus_ratio(a, b)` converts BONUS a:b (a new for every b held)
to `(b, a + b)`, so BONUS 1:1 = `(1, 2)`; a 10 -> 2 face-value split = `(1, 5)`.

An ex date is required by `CorporateActionEvent`. Evidence without an ex date is rejected
(`EX_DATE_REQUIRED`) rather than stored with an invented date; it can be recorded once the
record-date / ex-date notice exists.

## Trust boundary

Everything in a CSV/JSON file or on the command line is a claim: source category, source URL,
dates, ratios, amounts and the document sha256. A record becomes `VERIFIED_POINT_IN_TIME` only via
`attest(verifier_name, evidence, document_bytes)` with a `TrustedCorporateActionVerifier` registered
in code. The attestation (`TrustedCorporateActionAttestation`) is derived from the document bytes;
its sha256 is computed from those bytes. `decide()` then requires:

- identity match: symbol, exchange, source, action_ref, version, action type, lifecycle, document hash
  (else `ATTESTATION_MISMATCH`);
- publication proof (else `PUBLICATION_AVAILABILITY_UNVERIFIED`), equal to the claim;
- publication not after our retrieval (else `PUBLISHED_AFTER_RETRIEVAL`);
- attestation object actually issued by `attest()` for a currently registered verifier
  (else `UNTRUSTED_ATTESTATION`).

Ex date or terms not attested -> `VERIFIED_ANNOUNCEMENT` with `EX_DATE_UNVERIFIED` / `TERMS_UNVERIFIED`.
Any attested term that differs from the claim -> `ATTESTATION_MISMATCH` (not verified).

`TRUSTED_VERIFIERS` is empty in production (test asserted). Tests use a test-only
`TrustedFixtureActionVerifier`. The generic CLI never calls a verifier and has no
`--trusted` / `--force-verified` / `--official-confirmed` style option (test asserted; the full option
set is pinned). Unknown JSON/CSV fields such as `verifier` or `verification_status` are rejected as
`MALFORMED_SOURCE` before anything is written.

## Clock semantics

| Clock | Meaning | Used as availability? |
|---|---|---|
| `ex_date` | Economic event date | Never |
| `retrieved_at` | Our download time; receipt only | Never |
| `announced_at` | Attested publication time (date-only proof -> 00:00 IST that day) | — |
| `available_at` | Attested timestamp; date-only proof -> 23:59:59.999999 IST that day | Yes (the only one) |
| `observed_at` | Attested public observation = `available_at` (archive core requires `observed_at <= available_at`) | — |
| `ingested_at` | Archive write clock, set by `ingest()` only | Never |

Replay sees a record iff `VERIFIED_POINT_IN_TIME` and `observed_at <= available_at <= T`
(existing `eligible_at`, unchanged). Unverified and current-only records carry no clocks.

## Reconciliation definition

`VERIFIED_RECONCILIATION` is never produced from a notice alone. In V1 the only path is
`reconciled_revision()` (CLI: `--reconcile-symbol`), which takes no operator input and requires:

1. a SPLIT or BONUS record that is `VERIFIED_POINT_IN_TIME` with `evidence_state = VERIFIED_TERMS`
   and is the revision known at reconciliation time (not cancelled/superseded);
2. `VERIFIED_POINT_IN_TIME` archived bars (same source, same price basis) for the ex date and the
   previous session, at most 7 calendar days apart;
3. observed ex-date open / previous close within ±15% (log distance) of `ratio_from / ratio_to`,
   and closer to it than to 1.0;
4. an expected factor far enough from 1.0 to be distinguishable (|ln f| > 2·ln 1.15), otherwise
   `RECONCILIATION_PRICE_BASIS_INCONCLUSIVE` (e.g. BONUS 1:10).

The result is a new immutable record (`action_id` suffixed `+VERIFIED_BAR_PRICE_BASIS`) whose
`observed_at = available_at = max(announcement availability, both bars' availability)`. It names the
bar content hashes and the revision it reconciles. Contradicting prices give
`RECONCILIATION_PRICE_BASIS_CONTRADICTS_TERMS`. Two same-day share-count actions cannot each be
reconciled against the combined price move (test asserted) and stay unreconciled.

Not used in V1 (future work): share-capital filings and exchange adjustment files as reconciliation sources.

## Split/bonus factor policy

Unchanged rule: `factor *= ratio_from / ratio_to` for share-count actions with ex date in
`(after, through]`. `CorporateActionLedger` now resolves revisions per action key
(`details.action_key = source:exchange:symbol:action_ref`; legacy records group by `action_id`):

- per action, the latest verified revision available at T is used, plus its reconciliation revision if
  that is also available at T;
- the used revision must be `VERIFIED_RECONCILIATION`, else `CORPORATE_ACTION_RECONCILIATION_UNVERIFIED`;
- a share-count action in the window with no revision known at T fails closed (same as before), unless it is
  only an unverified claim for the same type and ex date as an already reconciled verified action;
- cancelled actions contribute nothing after the cancellation is available;
- two reconciled actions from different sources with the same type and ex date raise
  `CORPORATE_ACTION_DUPLICATE_ACROSS_SOURCES` instead of double counting.

Announcement knowledge before the ex date does not apply a factor: the factor depends only on whether
the ex date is inside the requested bar window. A window containing the ex date before the
reconciliation is available fails closed. Raw archived OHLC bars are never mutated (byte-identical
bar files asserted before/after reconciliation and factor calls).

## Dividends and rights

- DIVIDEND: amount, currency, ex date, record date, payment date, announcement clocks and source are
  stored; `dividends_as_of(symbol, T)` exposes causally known, non-cancelled dividends. Never a price
  factor, never reconciled, raw closes untouched. No total-return engine exists, so none is added;
  total-return labels remain future work.
- RIGHTS: ratio terms and `rights_price` are stored; never a split factor
  (`adjustment_support: UNSUPPORTED_V1_NO_THEORETICAL_EX_RIGHTS`). No theoretical ex-rights adjustment.

## Revisions and cancellations

| Case | Outcome |
|---|---|
| Same action id, identical content | `DUPLICATE_*` (idempotent) |
| Same action id, different terms | `CONFLICT` / `DUPLICATE_IDENTITY_CONFLICT`; original kept |
| New version without `revision_of` while a verified version exists | `CONFLICT` / `UNEXPLAINED_SAME_ACTION_REVISION` |
| `revision_of` names a missing version | `CONFLICT` / `REVISION_TARGET_MISSING` |
| Correction not strictly later than its target | `CONFLICT` / `REVISION_ORDER_INVALID` |
| Valid correction | New immutable revision, visible only from its own availability |
| Cancellation (`lifecycle=CANCELLED`, must name `revision_of` and restate terms) available before the ex date | New revision; earlier replay unchanged, later replay sees `CANCELLED`; the action never enters a factor |
| Cancellation or ex-date/terms correction available on/after the in-force revision's ex date | `CONFLICT` / `REVISION_AFTER_EFFECTIVE_DATE_WITHOUT_TRUSTED_PROOF`; not stored |

Nothing is deleted or overwritten.

### Lifecycle and effective-date rule (no retroactive erasure of economic history)

An action's economic effect is taken to start at **00:00 IST on its ex date** (`effective_start`;
conservative: anything published on the ex date itself counts as after the effect).
"In force" means the latest verified revision available before the new revision.

| Case | Result |
|---|---|
| Planned action, cancellation available before the ex date | Valid. Replay after the cancellation sees `CANCELLED`; no factor when the ex date arrives |
| Correction moving a future ex date / terms, available before the old ex date | Valid. The old date stops applying only from the correction's availability (no lookahead) |
| Cancellation/correction available after the ex date, action not yet reconciled | Rejected as conflict; the action stays unreconciled, so adjustment keeps failing closed (`RECONCILIATION_UNVERIFIED`) |
| Cancellation/correction available after the ex date of a `VERIFIED_RECONCILIATION` action | Rejected as conflict; the historical factor stays applied (never silently 1.0) |
| Same, but the evidence *claims* the earlier event never happened | Needs the trusted verifier to attest `prior_effect_disproved`; a claim without that proof is `ATTESTATION_MISMATCH` (verified path) or `UNVERIFIED` (generic CLI); neither changes history |
| Trusted verifier attests `prior_effect_disproved` | The revision is accepted and replaces history only from its own availability; earlier replays are unchanged |

Defence in depth: if such a record reaches the archive by another route, `CorporateActionLedger._resolve`
flags `CORPORATE_ACTION_EFFECTIVE_HISTORY_CONFLICT` (it walks every consecutive revision pair available
at T). `adjustment_factor` raises it for any window touching the affected ex dates,
`dividends_as_of` raises it for dividends, `archive_status` reports it, and `corporate_action_status`
reports `CONFLICT` with `effective_history_conflicts`. There is no CLI flag for `prior_effect_disproved`;
a CSV/JSON column only records the claim.

## CLIs

```
python -m app.historical_data.corporate_action_ingest --source-file actions.csv \
    --source NSE_FILINGS --source-category OFFICIAL_EXCHANGE_FILING [--record-unverified] [--dry-run]
python -m app.historical_data.corporate_action_ingest --reconcile-symbol RELIANCE
python -m app.historical_data.corporate_action_status [--symbols A,B] [--from D1 --to D2] [--at T] [--format text]
```

Ingest validates the file (schema `corporate-action-source-v1` for JSON; header columns for CSV)
before taking the lock, computes the document sha256, records `retrieved_at` in the receipt only,
takes `ArchiveLock`, runs `store.verify()` before mutation, and writes an immutable checksummed
receipt under `corporate_action_runs/`. Exit codes: 0 verified/reconciled, 1 stored but not
replay-eligible, 2 rejected/conflict/lock busy, 3 corruption.

Status is read-only (test asserts no file changes) and reports per symbol: action and record counts,
verified announcements, verified reconciled, unreconciled split/bonus, conflicts, earliest/latest ex
date, per share-count action state at T, actions in range, and whether the factor is safe
(`{"safe": true, "factor": …}` or the failure reason). Status: `HEALTHY`, `PARTIAL`,
`UNRECONCILED`, `CONFLICT`, `NO_HISTORY`, `CORRUPT` (exit 0 / 1 / 1 / 2 / 1 / 3).

## Real-source validation (2026-10-05)

Official NSE sources were reachable (`www.nseindia.com/api/corporates-corporateActions` and the
`nsearchives.nseindia.com` filing PDFs). The current NSE corporate-action feed for RELIANCE lists e.g.
`Bonus 1:1` and `Dividend - Rs 5.5 Per Share`; it is a current download and was not promoted.

| Case | Official source | Announcement (NSE broadcast) | Ex date | Ratio | Document sha256 |
|---|---|---|---|---|---|
| RELIANCE BONUS 1:1 | `RELIANCE_05092024151058_Reg30_OutcomeofBM.pdf` (board outcome) | 2024-09-05 15:10:58 IST | 2024-10-28 (record-date notice `RELIANCE_16102024200409_SE_16102024.pdf`, 2024-10-16 20:04:08 IST, sha256 `d5ce8446…e488`) | 1 new per 1 held -> `(1, 2)` | `b2c84125…31fb` |
| IRCTC SPLIT 10 -> 2 | `IRCTC_12082021141531_SEintimationforoutcomeofboardmeeting120821.pdf` | 2021-08-12 14:15:31 IST | 2021-10-28 (record date 2021-10-29, notice `IRCTC_29092021200231_…290921.pdf`, sha256 `9e5455f8…3ac3e`) | `(1, 5)` | `07fa2e5c…f55d647` |

Findings:

- The board outcomes only *recommend* the actions subject to shareholder/other approvals; the ex date
  comes from a later record-date notice. The announcement times above are read from the timestamp
  NSE embeds in the archive filename; that is a plausible broadcast clock but nothing authenticates it
  as a historical publication time.
- There is no code-registered NSE verifier that parses these PDFs and authenticates broadcast times, so
  terms are **not verified**; the claims were ingested through the generic CLI:
  default run `REJECTED` ×2 (`TRUSTED_VERIFIER_ATTESTATION_REQUIRED`, exit 2, nothing written);
  `--record-unverified` `ARCHIVED_UNVERIFIED` ×2 (exit 1); rerun `DUPLICATE_UNVERIFIED` ×2.
- Reconciliation is **not verified**: no `VERIFIED_POINT_IN_TIME` bars exist for 2021 or 2024
  (`--reconcile-symbol RELIANCE` -> `NOTHING_TO_RECONCILE`, since nothing verified exists to reconcile).
- Strict adjustment **may not** use either: status as of 2025-01-01 over 2024-10-01..2024-11-30 reports
  RELIANCE `UNRECONCILED`, factor `UNSAFE CORPORATE_ACTION_RECONCILIATION_UNVERIFIED`; IRCTC
  `UNRECONCILED` overall, factor 1.0 for that range (its split is outside it).
- Yahoo corporate actions were not promoted; current provider data can only be stored as `CURRENT_ONLY_UNVERIFIED`.

## Current blockers / limitations

- No production trusted verifier for NSE/BSE filings; real verified corporate actions: none.
- Reconciliation needs verified bars around the ex date; verified bar capture only started recently, so
  historical actions cannot be reconciled; future actions can, once the daily capture covers the ex date.
- Evidence without an ex date cannot be stored (model requires `ex_date`).
- Cancellations must restate the original terms (model validation requires ratios for SPLIT/BONUS).
- Effective start is 00:00 IST on the ex date; a cancellation published early on the ex date before the open is still treated as post-effective (fail closed).
- Price-basis reconciliation cannot separate multiple same-day share-count actions or small ratios.
- No total-return or theoretical ex-rights adjustments.

## Validation

`tests/test_discovery.py`, `test_forecast.py`, `test_valuation.py` and `test_fundamentals.py` do not exist
as single files; the matching `test_<area>*.py` groups were run instead.

| Command | Result |
|---|---|
| `pytest tests/test_corporate_action_reconciliation.py -q` | 66 passed |
| `pytest tests/test_historical_archive.py -q` | 55 passed |
| `pytest tests/test_backtesting_replay.py tests/test_backtesting_evaluation.py -q` | 69 passed |
| `pytest tests/test_historical_membership.py -q` | 92 passed |
| `pytest tests/test_daily_bar_capture.py tests/test_capture_operations.py -q` | 153 passed |
| `pytest tests/test_technical_v2*.py -q` | 78 passed |
| `pytest tests/test_discovery*.py tests/*universe*.py -q` | 123 passed |
| `pytest tests/test_forecast*.py -q` | 140 passed |
| `pytest tests/test_valuation*.py -q` | 131 passed |
| `pytest tests/test_fundamental*.py -q` | 42 passed |
| `pytest -q` | 2004 passed, 6 warnings (pre-existing; was 1938) |
| `python -m compileall app -q` | exit 0 |
| `git diff --check` | clean |
| pyflakes (new/changed files) | clean |

## Policy matrix

```
Generic CLI can create verified corporate action: NO
Yahoo current corporate actions promoted to verified history: NO
Ex date used as publication availability: NO
Ingestion/download time used as historical availability proof: NO
Unreconciled split/bonus can alter adjustment factor: NO
Dividend treated as split factor: NO
Rights treated as split factor: NO
Raw OHLC rewritten: NO
Production scoring/weights changed: NO
Live trading added: NO
```

## Effective-history review answers

```
Post-effective cancellation can erase a reconciled split/bonus: NO
Cancellation before ex-date can suppress future action: YES
Untrusted CLI cancellation can rewrite history: NO
Trusted proof required to alter already-effective history: YES
Raw OHLC rewritten: NO
Production scoring/weights changed: NO
Live trading added: NO
```
