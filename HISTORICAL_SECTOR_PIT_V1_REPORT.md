# Historical Sector Classification / Sector PIT V1

Goal: historical research uses the sector classification and sector benchmark
that were genuinely knowable at time T, never today's project configuration.
This milestone extends the existing `HistoricalSectorSnapshot` /
`SectorArchive`; there is no second sector archive.

## Modules

| File | Role |
| --- | --- |
| `app/historical_data/sector_evidence.py` | Provider-neutral contract: `HistoricalSectorEvidence`, `TrustedSectorAttestation`, `TrustedSectorVerifier`, `HistoricalSectorProvider`, empty trusted-verifier registry, `attest()`, `decide()`, `plan_revisions()`, `current_classification_records()` |
| `app/historical_data/sector_archive.py` | Scheme-aware causal resolution (`resolve`, `classification_as_of`, `timeline`, `feature_payloads`) |
| `app/historical_data/sector_ingest.py` | `python -m app.historical_data.sector_ingest` (offline, locked, receipted, all-or-nothing) |
| `app/historical_data/sector_status.py` | `python -m app.historical_data.sector_status` (read-only coverage report) |
| `app/historical_data/backtesting_adapter.py` | Optional `sectors_scheme` / `sector_scheme` pass-through; archive status distinguishes a verified sector without a verified benchmark |
| `tests/test_historical_sector_pit.py` | 60 tests covering the 48 required categories |

## Trust model

* Everything in a CSV/JSON file or on the command line is a **claim**: scheme,
  source, category, URL, version, dates, benchmark, file hash.
* The generic CLI never runs a verifier. Historical evidence is rejected by
  default with `TRUSTED_VERIFIER_ATTESTATION_REQUIRED`; with
  `--record-unverified` it is stored as `UNVERIFIED` with no `observed_at`,
  `available_at` or benchmark (the claimed benchmark is kept only in
  provenance). `UNVERIFIED` records are never replay-eligible.
* `VERIFIED_POINT_IN_TIME` requires `AttestedSectorEvidence` issued by
  `attest()` for a verifier registered in code (`register_trusted_verifier`).
  The verifier reads the source document bytes; `attest()` hashes them itself.
  The attestation must independently match symbol, exchange, scheme, sector,
  source, version, document SHA-256, valid-from, valid-until (if claimed),
  publication availability, revision target and, when the source defines one,
  the benchmark. Any disagreement is `ATTESTATION_MISMATCH`; an attestation not
  issued by `attest()` is `UNTRUSTED_ATTESTATION`; an unregistered verifier name
  is `UNTRUSTED_VERIFIER`.
* Only official categories (`OFFICIAL_INDEX_PROVIDER_FILE`,
  `OFFICIAL_EXCHANGE_CLASSIFICATION_FILE`) can verify. Archive captures,
  third-party datasets and user-supplied files stay unverified
  (`SOURCE_NOT_OFFICIAL_HISTORICAL`). Current-provider and project-config
  categories are rejected as historical evidence (`CURRENT_SOURCE_NOT_HISTORICAL`).
* **The production verifier registry is empty** (`TRUSTED_VERIFIERS = {}`;
  a test enforces it). Tests use a test-only `TrustedFixtureSectorVerifier`.
* The CLI option set is fixed by a test. There is no `--trusted`,
  `--force-verified`, `--official-confirmed` or `--verifier`; JSON keys such as
  `verifier`/`attestation` are rejected as malformed.

## Scheme identity

The scheme is part of record identity and of every query. Known verifiable
schemes: `NSE_INDEX_SECTOR`, `NSE_INDUSTRY_CLASSIFICATION`, `BSE_SECTOR`,
`GICS`, `NIC`. `PROJECT_SECTOR_CONFIG` is current-only. `CUSTOM_*` schemes are
accepted as claims but are never verifiable (`SCHEME_NOT_VERIFIABLE`). Any
other scheme is rejected (`UNKNOWN_SECTOR_SCHEME`).

`classification_as_of(symbol, T, scheme=...)` only considers that scheme, so a
`GICS` record can never satisfy `NSE_INDEX_SECTOR` and vice versa. Without an
explicit scheme, verified records from more than one scheme in force at T fail
closed with `AMBIGUOUS_SECTOR_SCHEME` (and `feature_payloads` raises).

## Current versus historical classification

`ConfiguredSectorProvider` remains `CURRENT_ONLY_UNVERIFIED_HISTORY` and already
returns UNKNOWN in historical replay mode. `sector_ingest --current-project-config`
archives today's configuration as `CURRENT_ONLY_UNVERIFIED`, scheme
`PROJECT_SECTOR_CONFIG`, with `valid_from = observed_at = available_at =` the
run time and version `<config version>@<run time>`. Re-running is a new
observation, never a conflict. Current snapshots cannot be backdated
(`CURRENT_SNAPSHOT_BACKDATED`) and are never used by replay, features or the
archive status sector channel.

Historical sectors are never inferred from the Angel instrument master, the
project config, company names, website labels, today's index membership,
tickers or market behaviour. Unknown stays `UNKNOWN` / `SECTOR_UNAVAILABLE`.

## Clocks

| Field | Meaning |
| --- | --- |
| `valid_from` | Effective start (date-only = 00:00 IST that day) |
| `valid_until` | Effective end, exclusive (only when proven) |
| `retrieved_at` | When we fetched the source; receipt only, never availability |
| `available_at` | Earliest defensible public availability, from attested publication |
| `observed_at` | Attested public-observation time (= `available_at`, archive rule `observed_at <= available_at`) |
| `ingested_at` | Archive write time |

`available_at` is never derived from `valid_from`, ingestion time or retrieval
time. A date-only publication is available from 23:59:59.999999 IST that day.

## Validity and reclassification

A verified record is in force at T when `available_at <= T`,
`valid_from <= T` and (`valid_until` unknown or `T < valid_until`). A record
with a later `valid_from` from the same scheme, published no earlier than its
predecessor, supersedes it from the later of its `valid_from` and
`available_at`. Example (tested):

* BANKS from 2024-01-01, FINANCIAL_SERVICES from 2025-04-01 published
  2025-03-01: 2025-03-31 → BANKS, 2025-04-01 → FINANCIAL_SERVICES.
* Same change published 2025-04-10: 2025-04-05 → BANKS (change not yet
  knowable), 2025-04-11 → FINANCIAL_SERVICES.
* A classification published after its effective date is invisible until
  publication. Earlier replays never change when later records arrive.

`feature_payloads()` emits one payload per causally resolved segment, so
validity windows are bounded by both classification validity and causal
availability, are gapless across a successor, and end at `until`.

## Benchmark history

The benchmark is stored on a verified record only when the trusted verifier
attests it. If the source defines none, the record is verified for the sector
with `benchmark = None`, warning `BENCHMARK_UNVERIFIED` and
`benchmark_verified: false`. Strict sector-relative-strength replay then fails
closed: `feature_payloads()` skips benchmark-less segments (and a benchmark-less
successor ends the predecessor's window), `FeatureArchive.historical_sector()`
returns UNKNOWN, and `archive_status` reports
`VERIFIED_SECTOR_BENCHMARK_UNVERIFIED`. `SECTOR_BENCHMARKS` (today's mapping)
is never copied into historical records.

## Conflicts and ambiguity

* Same identity (symbol, source, scheme, version), same content → `DUPLICATE`.
* Same identity, different content → `CONFLICT` (`DUPLICATE_IDENTITY_CONFLICT`).
* Correction: a new version naming `revision_of`, same source and scheme,
  published strictly later. It withdraws the corrected record only from its own
  availability. Missing target → `REVISION_TARGET_MISSING`; not strictly later
  → `REVISION_ORDER_INVALID`.
* Overlapping verified records in one scheme with different sector/benchmark
  and no supersession or explicit revision → planner `CONFLICT`
  (`AMBIGUOUS_HISTORICAL_SECTOR`). If such records reach the archive anyway,
  `classification_as_of`, `feature_payloads`, `build_feature_archive` and
  `archive_status` fail closed with `AMBIGUOUS_HISTORICAL_SECTOR`. Agreeing
  overlapping sources are not ambiguous. No arbitrary latest record is chosen.
* Ingest runs are all-or-nothing: any rejected row or conflict means nothing is
  written (`NOT_WRITTEN_BATCH_REJECTED`). Duplicate (symbol, valid_from) rows in
  one file are rejected.

## Ingest and status commands

`sector_ingest` validates every row before taking `ArchiveLock`, runs
`store.verify()` under the lock, plans revisions against stored records, appends
through `SectorArchive.ingest` and writes an immutable checksummed receipt to
`sector_runs/`. Exit codes: 0 all verified, 1 stored but not replayable,
2 rejected/conflict/lock busy, 3 corruption or unclear lock.

`sector_status` (read-only; does not create the archive) reports per symbol and
scheme: total / verified / current-only / unverified counts, earliest and latest
verified `valid_from`, the classification in force now, replay intervals, gaps,
ambiguous overlaps, conflicts (from receipts and quarantine), missing-benchmark
periods and `strict_sector_replay_safe` for `--from/--to`. Statuses: `HEALTHY`,
`PARTIAL`, `UNAVAILABLE`, `AMBIGUOUS`, `CONFLICT`, `NO_HISTORY`, `CORRUPT`
(archive or receipt checksum failure).

## Replay integration

Unchanged architecture: `build_feature_archive(..., sectors_until=...)` →
`SectorArchive.feature_payloads()` → `FeatureArchive.historical_sector()`.
`sectors_scheme` is an optional pass-through. Tests prove the right sector at T,
invisibility of future changes, that current config cannot satisfy replay, that
missing benchmarks block strict features and that ambiguity fails closed.

## Real-source validation (2026-10-05)

| Item | Result |
| --- | --- |
| Current official list | `https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv`, HTTP 200, SHA-256 `f5ba4027d935ae72879d5c24bbebf0e8439ec8ed504ffdf4175fde69206244b3`. ITC → "Fast Moving Consumer Goods", RELIANCE → "Oil Gas & Consumable Fuels". Current only. |
| Archived list | Internet Archive capture `20210615183523` of the same URL, SHA-256 `ebf5372eba6be1318abe3d6b143af2280bb8d996b41bee7ee8d8c7b47912f646`. ITC → "CONSUMER GOODS", RELIANCE → "OIL & GAS". |
| Ingest (default) | Scheme `NSE_INDUSTRY_CLASSIFICATION`, category `ARCHIVED_OFFICIAL_FILE_CAPTURE`: both rows `REJECTED` (`SOURCE_NOT_OFFICIAL_HISTORICAL`), exit 2, nothing written. |
| Ingest `--record-unverified` | Both `ARCHIVED_UNVERIFIED`, `available_at` and benchmark empty; rerun → 2 `DUPLICATE_UNVERIFIED`. |
| Current project config | RELIANCE → ENERGY / `^CNXENERGY`, TCS → IT / `^CNXIT`, both `CURRENT_ONLY_UNVERIFIED`, valid from the run time. |
| Status | `UNAVAILABLE` for every symbol and scheme; strict replay unsafe. |

The list shows the industry label at the capture time but proves neither when
NSE published that classification nor when it took effect, and it defines no
benchmark. The industry taxonomy also changed between 2021 and today. It
therefore stays unverified. **No real historical sector classification is
verified after this PR.**

## Unsupported sources and schemes

* No production verifier exists for NSE Indices, NSE industry classification,
  BSE or GICS documents.
* Archive captures, third-party datasets, user files, the Angel instrument
  master, `SECTOR_BENCHMARKS` and the project config cannot verify.
* `CUSTOM_*` schemes are never verifiable.

## Remaining gaps

* A source-specific verifier is needed for an official document that states the
  classification, its effective date and its publication date (and ideally the
  sector index used as benchmark).
* Until then strict sector replay on real data reports `SECTOR_UNAVAILABLE`.
* Ticker renames require explicit evidence; none is inferred.
* The archive still allows one writer at a time (`ArchiveLock`).

## Validation

| Command | Result |
| --- | --- |
| `pytest tests/test_historical_sector_pit.py -q` | 60 passed |
| `pytest tests/test_historical_archive.py -q` | 55 passed |
| `pytest tests/test_backtesting_replay.py tests/test_backtesting_evaluation.py -q` | 69 passed |
| `pytest tests/test_historical_membership.py -q` | 92 passed |
| `pytest tests/test_corporate_action_reconciliation.py -q` | 66 passed |
| `pytest tests/test_daily_bar_capture.py tests/test_capture_operations.py -q` | 153 passed |
| discovery / universe / sector tests | 180 passed |
| `pytest tests/test_technical_v2_*.py -q` | 78 passed |
| `pytest tests/test_forecast_*.py -q` | 140 passed |
| `pytest tests/test_valuation*.py -q` | 131 passed |
| `pytest tests/test_fundamental_*.py -q` | 42 passed |
| `pytest -q` | 2064 passed, 6 warnings (unchanged) |
| `python -m compileall app -q`, `git diff --check`, pyflakes | clean |

## Policy matrix

```
Current sector config backdated into historical replay: NO
Generic CLI can create VERIFIED_POINT_IN_TIME sector history: NO
Today's benchmark mapping backdated: NO
Sector effective date automatically treated as publication availability: NO
Current Angel/universe data used to infer historical sector: NO
Ambiguous historical classifications silently resolved: NO
Missing historical benchmark silently substituted: NO
Production scoring/weights changed: NO
Live trading added: NO
```
