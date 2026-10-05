# Historical Universe / Membership Capture V1

Baseline: `master` at `2298bd7`. Adds a provider-independent membership source
contract, an offline fail-closed ingestion CLI and a read-only coverage report.
Everything is stored through the existing `HistoricalUniverseSnapshot` ->
`validate_universe` -> `UniverseArchive.ingest` path and consumed through the
existing `UniverseArchive.membership_snapshots` -> `MembershipSnapshot` ->
`app.backtesting.archives.universe_at` path. No existing module changed.

**Real outcome: no verified historical membership exists yet. Real strict replay
on universe membership stays `UNAVAILABLE` (`status: NO_HISTORY`).**

## Trust model (review fix)

| Layer | What it is | Can it verify? |
| --- | --- | --- |
| Evidence claims | Local CSV/JSON, CLI flags and file fields: `source_category`, `source_reference`, effective/publication dates, `declared_count`, `complete`, the document SHA-256 | **Never.** A SHA-256 proves file identity only, not that NSE published it, nor the dates or completeness |
| Verification authority | A `TrustedMembershipVerifier` registered in code (`TRUSTED_VERIFIERS`), run through `attest(verifier_name, evidence, document_bytes)`, which issues a `TrustedMembershipAttestation` | Yes, only when the facts it derives from the document match every claim |

- `decide()` produces `VERIFIED_POINT_IN_TIME` only for an attestation issued by
  a registered verifier. Every one of these must match the claims: the
  universe, source, version, document hash, symbols, delisted symbols, effective
  date and publication time. The attestation must also confirm the list is
  complete.
- `TrustedMembershipAttestation` records: verifier, verifier version, source type,
  universe, source, version, document SHA-256, symbols, delisted symbols, the
  proven effective date (or none) and publication time (or none), whether the
  list is complete, and the basis.
- Missing proof gives the matching reason and the record stays unverified:
  `EFFECTIVE_DATE_UNVERIFIED`, `PUBLICATION_AVAILABILITY_UNVERIFIED` or
  `INCOMPLETE_CLAIMED_UNIVERSE`. Any mismatch gives `ATTESTATION_MISMATCH`.
  An attestation that was not issued by `attest()`, or whose verifier is no longer
  registered, gives `UNTRUSTED_ATTESTATION`.
- The generic CLI never calls a verifier and has no `--trusted`, `--force-verified`,
  `--verified` or similar option. Its historical evidence is always rejected with
  `TRUSTED_VERIFIER_ATTESTATION_REQUIRED`, or stored as `UNVERIFIED` with
  `--record-unverified`. JSON keys like `verifier`, `attestation` or
  `verification_status` are rejected as malformed.
- **`TRUSTED_VERIFIERS` is empty in production:** no trustworthy NSE historical
  membership verifier exists yet, so verified ingestion is unavailable. Tests use a
  test-only `TrustedFixtureMembershipVerifier`.

## New files

| File | Purpose |
| --- | --- |
| `app/historical_data/membership.py` | Universe registry, `MembershipEvidence`, `HistoricalMembershipProvider` protocol, `decide()`, revision planning, current-snapshot wrapper |
| `app/historical_data/membership_ingest.py` | `python -m app.historical_data.membership_ingest` (offline CSV/JSON ingestion, receipts) |
| `app/historical_data/membership_status.py` | `python -m app.historical_data.membership_status` (read-only coverage) |
| `tests/test_historical_membership.py` | Membership tests |

## Provider / source contract

A `HistoricalMembershipProvider` returns `MembershipEvidence` (claims, never a
verdict): `universe_id`, `exchange`, `source`, `source_category`,
`evidence_kind`, `version`, `symbols`, `membership_as_of` + `effective_basis`,
`available_at` + `availability_basis`, `retrieved_at` (our retrieval time),
`completeness`, `declared_count`, `source_reference`, `source_document_id`,
`source_document_sha256`, `delisted_symbols`, `valid_until`, `revision_of`,
`nominal_size_exception`, `provenance`.

`decide()` converts evidence into one of three existing record kinds:

| Evidence | Stored as | Replay-eligible |
| --- | --- | --- |
| Trusted-verifier attestation matching all claims: official historical source, proven effective date, proven publication date/time, complete list, published before retrieval | `VERIFIED_POINT_IN_TIME`, `SURVIVORSHIP_FREE_VERIFIED`, `includes_delisted=True` | Yes |
| Any generic CLI/file input, however it is labelled | Rejected (`TRUSTED_VERIFIER_ATTESTATION_REQUIRED`); with `--record-unverified`, `UNVERIFIED` | No |
| Anything weaker (archive capture, unknown publication, partial list, unofficial) | Rejected by default; with `--record-unverified`, `UNVERIFIED`, `NOT_SURVIVORSHIP_FREE`, no `observed_at`/`available_at` | No |
| Current snapshot (Angel instrument master, today's index file) | `CURRENT_ONLY_UNVERIFIED`, `NOT_SURVIVORSHIP_FREE`, dated at retrieval | No |

Hard failures (raise, nothing written): unknown universe id, identity mismatch,
missing effective date, missing/invalid provenance (historical sources need a
source reference and a SHA-256 of the document), malformed file, duplicate
symbols, claimed-complete list whose count differs from the declared count or
the index's nominal size, future-dated evidence, backdated current snapshot.

`CurrentUniverseMembershipProvider` wraps the live universe service and can
only ever produce `CURRENT_SNAPSHOT` evidence.

## Universe identity

Registered ids: `NSE_NIFTY_50`, `NSE_NIFTY_NEXT_50`, `NSE_NIFTY_100`,
`NSE_NIFTY_200`, `NSE_NIFTY_500` (index constituents, nominal sizes 50/50/100/200/500),
`NSE_LISTED_EQUITY` (exchange-wide). Custom scan universes must use a
`CUSTOM_` prefix and can never carry official index/exchange evidence; custom
evidence can never be filed under an index id. Each id is its own archive
partition; a NIFTY 50 snapshot never answers a NIFTY 500 request. An index with
a legitimately different count (e.g. a DVR share) needs an explicit
`nominal_size_exception` text.

## Point-in-time clocks

- `membership_as_of`: effective date. A bare date means 00:00 IST that day.
- `available_at`: from the source only. `--published-at` (timestamp with offset)
  or `--publication-date` (available from 23:59:59.999999 IST that day). Never
  the download or ingestion time, never the effective date.
- `MembershipEvidence.retrieved_at` is our local retrieval time. It is kept only in
  the receipt (`retrieved_at`) and is never used as availability.
- In a stored verified record, `observed_at` is the **attested public observation
  time**, not our retrieval time. `available_at` is the attested public
  availability time. The two are equal because the archive core requires
  `observed_at <= available_at` and this PR does not change that rule. The record
  says so in `provenance.observed_at_semantics =
  PUBLIC_OBSERVATION_AT_ATTESTED_PUBLICATION_NOT_RETRIEVAL_TIME`. Keeping
  retrieval time out of the record also makes re-ingesting the same document a
  `DUPLICATE`.
- A publication time later than our retrieval time is contradictory and is not
  verified.
- Replay boundary is unchanged: a snapshot is used from
  `max(membership_as_of, available_at)` until its successor's boundary or its
  `valid_until`.

## Survivorship rules

`SURVIVORSHIP_FREE_VERIFIED` is only assigned to verified, complete, official
historical lists. Delisted members stay in `symbols` and are listed in
`delisted_symbols`; they are never dropped. Missing historical members are never
inferred; renamed tickers are never mapped (the old and new symbols are different
members unless separate explicit evidence says otherwise). Current lists are
always `NOT_SURVIVORSHIP_FREE`.

## Revision / conflict behaviour

| Case | Result |
| --- | --- |
| Same universe + source + version, identical content | `DUPLICATE_*`, nothing appended |
| Same universe + source + version, different symbols | `CONFLICT` (`DUPLICATE_IDENTITY_CONFLICT`), quarantined by the existing archive |
| Same universe + effective date, other version, different symbols, no `--revision-of` | `CONFLICT` (`CONFLICTING_SOURCE_REVISION`) |
| `--revision-of X`, X exists, published after X | New immutable record; replay switches at the revision's availability |
| `--revision-of X`, X missing / revision not published after X | `CONFLICT` (`REVISION_TARGET_MISSING` / `REVISION_ORDER_INVALID`) |

Nothing existing is modified. Ingestion holds the existing archive lock
(`CAPTURE_ALREADY_RUNNING` on contention), runs `ArchiveStore.verify()` first
(corruption -> exit 3, nothing written), and writes an immutable checksummed
receipt to `<root>/membership_runs/`.

## CLI

```
python -m app.historical_data.membership_ingest --source-file notice.csv \
  --universe-id NSE_NIFTY_50 --source NSE_INDICES \
  --source-category OFFICIAL_INDEX_CONSTITUENT_FILE \
  --source-reference https://www.niftyindices.com/... --version 2024-09 \
  --effective-date 2024-09-30 --published-at 2024-08-23T13:55:00+05:30 \
  --declared-count 50 --complete [--revision-of V] [--dry-run] [--record-unverified]
python -m app.historical_data.membership_status [--universe-id NSE_NIFTY_50] [--format text]
```

Everything given to this CLI is a claim. It can never create a
`VERIFIED_POINT_IN_TIME` record.

Inputs: NSE-format CSV (`Symbol` column required, optional `Status` column where
`DELISTED` marks delisted members) or JSON with schema
`historical-membership-source-v1` (unknown keys rejected). Metadata given in
both the file and the command line must agree. Exit codes: 0 verified
archived/duplicate (only through the trusted-verifier API, never from this CLI), 1 stored but not replay-usable (current/unverified),
2 rejected/conflict/lock busy, 3 corruption/ambiguous lock.

Status reports per universe: snapshot counts by verification status, verified
count, earliest/latest effective date, replay coverage interval, intervals,
coverage gaps (always including "before first coverage"), includes-delisted,
survivorship status (`SURVIVORSHIP_FREE_VERIFIED_WITHIN_COVERAGE` only for
gap-free verified coverage, otherwise `PARTIAL_SURVIVORSHIP_COVERAGE` or
`UNAVAILABLE`), ingest outcomes/reasons from receipts, quarantine counts, and a
warning that the latest snapshot is carried forward until a successor. Outside
coverage the universe is `UNAVAILABLE_FOR_STRICT_REPLAY`. Status is read-only and
never creates the archive root.

## Real source validation (2026-10-05/06)

| Source | Evidence | Result |
| --- | --- | --- |
| Official NSE Indices press release `https://www.niftyindices.com/Press_Release/ind_prs23082024.pdf` (SHA-256 `efc8eab5d129eaa2219e10b57ab9a5c3ce2d0cd7b8c5ebd2c7b6bc244a38b2b8`) | Dated "Mumbai, August 23, 2024"; HTTP `Last-Modified: Fri, 23 Aug 2024 08:25:00 GMT`; NIFTY 50 changes "effective from September 30, 2024 (close of September 27, 2024)": excluded DIVISLAB, LTIM; included BEL, TRENT | Proves the change and its effective/publication dates, but is a change notice, not a full constituent list. Not ingested as a snapshot. |
| Internet Archive captures of `https://archives.nseindia.com/content/indices/ind_nifty50list.csv` at 2023-05-22 05:12:28Z, 2024-02-05 22:28:33Z, 2025-08-07 04:27:04Z | 50 rows each. 2023-05 -> 2024-02: removed HDFC, added LTIM. 2024-02 -> 2025-08: removed BPCL, BRITANNIA, DIVISLAB, LTIM, UPL; added BEL, ETERNAL, JIOFIN, SHRIRAMFIN, TRENT (consistent with the Aug 2024 notice) | Ingested as `ARCHIVED_OFFICIAL_FILE_CAPTURE`: default run `REJECTED` (`SOURCE_NOT_OFFICIAL_HISTORICAL`, `EFFECTIVE_DATE_UNVERIFIED`, `PUBLICATION_AVAILABILITY_UNVERIFIED`, `TRUSTED_VERIFIER_ATTESTATION_REQUIRED`), exit 2; with `--record-unverified`, stored `UNVERIFIED` / `NOT_SURVIVORSHIP_FREE` |
| The 2024-02 archived file re-submitted with false claims: `OFFICIAL_INDEX_CONSTITUENT_FILE`, an nseindia.com reference, effective and publication dates, `--complete --declared-count 50` | Fabricated official claims | `REJECTED` (`TRUSTED_VERIFIER_ATTESTATION_REQUIRED`), exit 2, nothing written |
| Current official CSV (`nsearchives.nseindia.com`) | 50 rows, today | `ARCHIVED_CURRENT_ONLY`; the same file with `--effective-date 2020-01-01` -> `REJECTED CURRENT_SNAPSHOT_BACKDATED` |
| Status of that real archive | `NO_HISTORY`; 0 verified, 3 unverified, 1 current-only; survivorship `UNAVAILABLE` | Strict replay cannot use any of it |

Why no verified snapshot: a third-party capture proves only that a file existed
at capture time; it does not prove when NSE first published that list or the
exact effective date. Building a full list from an archived file plus later
change notices would require inferring every intermediate change, which this
milestone forbids. Strict replay therefore stays `UNAVAILABLE`.

**Source still required:** for each rebalance, an official full constituent
list for the universe with its effective date and an official publication date
(e.g. NSE Indices' semi-annual reconstitution press release plus the official
post-rebalance constituent file, or an NSE Indices historical constituent
dataset), retained with its SHA-256. It also needs a source-specific
`TrustedMembershipVerifier` that proves publication independently of operator
input, for example by fetching the document from the official host and parsing
its own dated content. Until such a verifier exists and is reviewed, a
user-supplied file can only be recorded as `UNVERIFIED` evidence.

## Unsupported / not covered

- No registered BSE or sector/thematic indices; unknown ids are rejected.
- `NSE_LISTED_EQUITY` historical files (NSE securities lists by date) are
  supported by the contract but no source was ingested.
- Ticker alias mappings are not implemented; renames are separate members.
- Change-notice-only (delta) ingestion is not supported; only full lists.
- Sector classification history is still unavailable.

## Validation

| Command | Result |
| --- | --- |
| `pytest tests/test_historical_membership.py -q` | 92 passed |
| `pytest tests/test_historical_archive.py -q` | 55 passed |
| `pytest tests/test_backtesting_replay.py tests/test_backtesting_evaluation.py -q` | 69 passed |
| discovery / dynamic universe tests | 118 passed (discovery*, dynamic_universe, universe_selection; 2 pre-existing warnings) |
| `pytest tests/test_daily_bar_capture.py tests/test_capture_operations.py -q` | 153 passed |
| Technical V2 | 78 passed |
| Forecast | 140 passed |
| Valuation | 131 passed |
| Fundamentals | 42 passed |
| `pytest -q` | 1938 passed, 6 pre-existing warnings (was 1846 before this PR) |
| `python -m compileall app -q` | exit 0 |
| `git diff --check` | clean |

The 24 trust-model regression cases from the review are in the same file
(`test_fabricated_csv_claims_never_verify`, `test_reference_domain_and_date_strings_cannot_bypass_verifier`,
`test_trusted_verifier_without_proof_does_not_verify`, `test_trusted_attestation_hash_or_source_mismatch_rejected`,
`test_generic_cli_has_no_trust_bypass_option`, `test_no_trusted_verifier_registered_in_production`, and others).
The 38 original cases map to `tests/test_historical_membership.py` (sections are
numbered in the file). Cases 33-38 check byte identity with `2298bd7` for
Technical V2, Decision/Risk engine, Discovery, Forecasting, Valuation, daily
capture, capture operations, the archive core (`store`, `models`, `validation`,
`ingestion`, `universe_archive`), `app/data` and `app/backtesting`.

## Policy matrix

```
Generic CLI metadata can create VERIFIED_POINT_IN_TIME: NO
Local arbitrary CSV can be promoted by claiming OFFICIAL source: NO
NSE-looking URL alone proves authenticity: NO
Trusted source-specific verifier required for verified promotion: YES
Real verified historical membership available after this PR: NO
Current universe backdated: NO
Current universe backdated into historical replay: NO
Today's Angel instrument master treated as survivorship-free: NO
Historical membership can be visible before source availability: NO
Removed/delisted historical members silently dropped: NO
Membership conflicts silently resolved: NO
Production scoring/weights changed: NO
Live trading added: NO
```
