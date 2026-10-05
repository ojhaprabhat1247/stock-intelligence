# Historical Archive / Data Reconstruction V1

## Summary

`app/historical_data` adds a persistent, immutable, versioned point-in-time archive behind the existing
`app/backtesting` replay contracts. It answers "at historical time T, which data version was genuinely
available?" for market bars, filing revisions, corporate actions, universe membership and sector
classifications. Nothing in production scanning, forecasting, valuation, discovery, Technical V2 or the
Decision Engine changed; replay, labels and storage in `app/backtesting` are byte-identical to `fbcfb0d`.

The real validation produced **verified point-in-time NSE filing revisions** (20 records, RELIANCE and TCS)
and **only current-only market bars and corporate actions** (143 records). Real strict replay over market
bars is therefore still not possible: it fails closed with `HISTORICAL_BAR_VERSIONS_UNVERIFIED`.

## Architecture

| Module | Responsibility |
| --- | --- |
| `models.py` | Provider-neutral frozen records: `HistoricalBarVersion`, `HistoricalFundamentalRevision`, `CorporateActionEvent`, `HistoricalUniverseSnapshot`, `HistoricalSectorSnapshot`, `DataVintage`/`ArchiveRecordIdentity`, `VerificationStatus`, `Reason` |
| `validation.py` | Per-record validation and conflict detection against already stored records |
| `store.py` | `ArchiveStore`: append-only checksummed JSONL, quarantine, manifest log, fingerprints |
| `manifests.py` | `ArchiveManifest`, deterministic content versions |
| `ingestion.py` | `ingest()`: coerce, validate, deduplicate, quarantine, append, write manifest |
| `market_archive.py` | `MarketArchive`, `VintagedBarArchive`, `bars_from_current_download` |
| `fundamental_archive.py` | `FundamentalArchive`: revision selection, `FundamentalHistory` adapter |
| `corporate_actions.py` | `CorporateActionLedger`: as-of knowledge, fail-closed adjustment factor |
| `universe_archive.py` | `UniverseArchive`: verified membership, `MembershipSnapshot` adapter |
| `sector_archive.py` | `SectorArchive`: verified classifications, `FeatureArchive(sectors=...)` payloads |
| `backtesting_adapter.py` | `build_feature_archive`, `membership_snapshots`, `archive_status` |

Provider-specific code lives only in the conversion helpers (`bars_from_current_download`,
`snapshot_from_current_universe`, `snapshot_from_current_classification`) and in
`validate_historical_archive.py`; core models know nothing about Yahoo, NSE or Angel.

## Point-in-time rule

A record is eligible at T only if it is `VERIFIED_POINT_IN_TIME` and
`observed_at <= available_at <= T` (`ArchiveRecordMixin.eligible_at`). Availability is an attested clock
carried by the record. It is never derived from a candle date, period end, meeting date, ingestion time or
download time; records without real clocks keep `observed_at`/`available_at` empty and can never be eligible.

Verification states:

- `VERIFIED_POINT_IN_TIME`: carries real observation/availability clocks and a `verification_basis` in provenance.
- `CURRENT_ONLY_UNVERIFIED`: a current provider snapshot; usable for inspection, never for replay.
- `UNVERIFIED`: anything else.

A `VERIFIED_POINT_IN_TIME` claim without clocks or without `verification_basis` is rejected as
`UNVERIFIABLE_BACKDATED_CURRENT_DATA`.

## Storage

`ArchiveStore(root)` layout:

```
<root>/records/<record_type>/<url-quoted partition>.jsonl   # one file per symbol / universe id
<root>/quarantine/<record_type>.jsonl                       # rejected payloads + reason
<root>/manifests.jsonl                                      # one manifest per ingestion
```

- Every line is canonical JSON (`app.backtesting.models.canonical`) holding the record and its content hash.
- Append only: existing bytes are verified, never rewritten; a batch is sorted deterministically.
- Writes go to a temp file, `fsync`, then `os.replace` (atomic on POSIX). A failed write leaves the old file intact.
- Corruption detection on every read: non-canonical lines, unreadable lines, truncation (missing final newline),
  hash mismatches and records in the wrong partition raise `ArchiveCorruptionError`.
- Manifests store per-file `{lines, sha256}` fingerprints; `verify_fingerprints` proves earlier content is
  byte-identical while permitting later appends. `ArchiveStore.verify()` re-checks everything.
- No new dependencies, no secrets. Single writer (no lock); partitions keep per-symbol reads cheap over
  multi-year histories.

## Manifests and versioning

Each `ingest()` writes an `ArchiveManifest` with archive id, creation time, record type, source, date range,
symbol/record counts, accepted/duplicate/rejected counts and rejection reasons, schema versions,
`content_version`, `archive_state_version`, file fingerprints, verification counts and status
(`VERIFIED_POINT_IN_TIME` / `MIXED` / `UNVERIFIED` / `EMPTY`), the point-in-time guarantee, known
limitations, calendar version hashes and git code identity.

`content_hash` excludes `ingested_at`, and `content_version` is the hash of the sorted record content
hashes. Re-downloading identical data at a different time yields the same version and is stored as a
duplicate, not a new line; any material change produces a new version.

## Market vintage semantics

`HistoricalBarVersion` separates `event_time` (candle), `observed_at`, `available_at`, `ingested_at` and
`version`. Identity is `(symbol, source, interval, event_time, version)`; vintage key adds `available_at`.

- Several vintages per candle are stored side by side; `latest_as_of(T)` and `VintagedBarArchive.as_of`
  choose, per candle, the latest vintage available by T. Later vintages never alter an earlier replay.
- Rejected: malformed timestamps, impossible OHLC (non-positive, `low > min(open, close)`,
  `high < max(open, close)`, negative volume, missing price), `observed_at > available_at`, future-dated
  availability, availability before the candle's exchange-local date, conflicting equal-version records,
  inconsistent exchange identity, and `comparable_prices_verified` on non-verified data.
- `VintagedBarArchive` subclasses the existing `BarArchive`, then hands the selected rows to the unchanged
  Technical V2 `eligible_bars` (completion, sessions, calendar). Its `version` names the vintage stream;
  `prepare_context`'s `eligible_hash` identifies the exact content used at T.
- `bars_from_current_download` always produces `CURRENT_ONLY_UNVERIFIED` records with no clocks. The adapter
  turns them into a plain `BarArchive` with `UNVERIFIED_CURRENT_VINTAGE`, so `BarArchive.as_of` raises
  `HISTORICAL_BAR_VERSIONS_UNVERIFIED`.

## Fundamental revision semantics

`HistoricalFundamentalRevision` is one filed version of one period (never a computed analysis). It keeps
period identity, period start/end, revision id and kind (`ORIGINAL`/`CORRECTED`/`REVISED`), publication and
revision timestamps, availability basis, reporting basis, currency, source URL, EPS metadata, company-type
metadata with its own source and availability, source record id and source content hash.

- Selection: latest revision with `available_at <= T` per `(symbol, source, period_type, period, reporting_basis)`.
- Rejected: duplicate revision id with different payload (`DUPLICATE_IDENTITY_CONFLICT`), two revisions
  available at the same instant with different values (`CONFLICTING_FINANCIAL_REVISION`), a second original,
  a revision not later than the original, `revised_at` outside `[published_at, available_at]`
  (`IMPOSSIBLE_REVISION_ORDERING`), availability before period end, verified records without a source URL or
  verified publication basis.
- `FundamentalAnalysis`, `FundamentalHistory` or any non-record object is rejected as
  `CURRENT_ANALYSIS_NOT_ARCHIVED_HISTORY`; only the type name is quarantined.
- `to_fundamental_history` rebuilds `FinancialPeriod`s (with `historical_version_available`, `revision_id`,
  `observed_at`, `available_at`) for verified revisions only; the existing `FeatureArchive` /
  `select_history` path then picks the latest available revision at each T. Mixed reporting bases or sources
  must be selected explicitly.

## Corporate actions

`CorporateActionEvent` keeps announcement time, observed/available clocks, ex/record/effective dates, action
type (split, bonus, rights, dividend, merger, demerger), ratio and details, source, verification status and
reconciliation status (`UNRECONCILED` / `VERIFIED_RECONCILIATION` + source).

- `known_as_of(T)` returns only verified announcements available by T.
- The ledger never rewrites prices or EPS. `adjustment_factor` is an explicit research call that raises
  `CORPORATE_ACTION_RECONCILIATION_UNVERIFIED` if any split/bonus in the window is unverified, not yet
  available at T, or unreconciled. A `VERIFIED_RECONCILIATION` claim on unverified data is rejected.
- `archive_status` reports `CORPORATE_ACTION_RECONCILIATION_UNVERIFIED` when an unreconciled share-count
  action falls inside a symbol's bar range.

## Universe snapshots

`HistoricalUniverseSnapshot` keeps universe id, symbols, delisted symbols, membership-as-of, availability,
optional `valid_until`, source, version, content hash, `includes_delisted` and a mandatory
`survivorship_status` (`SURVIVORSHIP_FREE_VERIFIED`, `DELISTING_COVERAGE_UNVERIFIED`,
`NOT_SURVIVORSHIP_FREE`).

- `snapshot_as_of(T)` requires a verified snapshot known and effective by T, else
  `VERIFIED_MEMBERSHIP_SNAPSHOT_REQUIRED`.
- `membership_snapshots` converts verified snapshots into the existing `MembershipSnapshot` intervals for
  `UniverseMode.VERIFIED_POINT_IN_TIME_UNIVERSE`.
- `snapshot_from_current_universe` dates the current Angel instrument master at its observation time with
  `CURRENT_ONLY_UNVERIFIED` and `NOT_SURVIVORSHIP_FREE`. It is never selectable. `SURVIVORSHIP_FREE_VERIFIED`
  requires verified data that includes delisted symbols.
- No real historical membership source was available, so no universe was ingested.

## Sector limitations

`HistoricalSectorSnapshot` keeps scheme, version, sector id/name, benchmark, effective interval and
availability. `feature_payloads` feeds verified classifications into `FeatureArchive(sectors=...)` with
`valid_until` bounded by the next known version. `snapshot_from_current_classification` stores the current
sector configuration as `CURRENT_ONLY_UNVERIFIED`, effective only from its observation time, so it never
reaches replay. No historical classification source exists; replay keeps `sector_id = UNKNOWN` and
`archive_status` reports `HISTORICAL_SECTOR_CLASSIFICATION_UNAVAILABLE`.

## Backtesting integration

```python
from app.historical_data import ArchiveStore
from app.historical_data.backtesting_adapter import build_feature_archive, membership_snapshots
features = build_feature_archive(ArchiveStore(root), symbols, benchmarks=("^NSEI",), sectors_until=last_t)
run_backtest(request, features, outcomes, output_root=...)   # outcomes: separate OutcomeStore
```

The adapter returns the existing `FeatureArchive`, so `prepare_context`, `replay` and `run_backtest` are
unchanged. Archive data feeds features only; labels still require a separately constructed `OutcomeStore`
after snapshots are frozen. `archive_status(store, symbols, T)` reports each channel's readiness with an
explicit reason instead of neutral values.

Persistence: a persisted bar archive records its kind. `bar_archive_payload` (in `app/backtesting/storage.py`)
adds `archive_kind: "VINTAGED"` for `VintagedBarArchive`, and that tag is included in its `content_hash`.
`bar_archive_from_payload` rebuilds the class from a fixed allowlist (`PLAIN`, `VINTAGED`) and rejects unknown
kinds. Payloads without a tag load as a plain `BarArchive`, so existing caches and bundles keep the same bytes
and hashes. `RunStorage.cache_archive`/`load_bar_archive` and the runner CLI (`load_feature_bundle`) both use
this factory. `feature_bundle(store, symbols)` writes the `--features` JSON for
`python -m app.backtesting.runner`. A reload gives the same latest-eligible vintage at T, and editing or
removing the kind tag fails the checksum.

Correction to the first version of this report: it said a plain `BarArchive` reload of multi-vintage rows fails
on duplicate candles. That was never tested, and it is wrong. Technical V2 `eligible_bars` already keeps only
the latest eligible revision for each candle, so an untagged reload selects the same bars. A test now checks
this. The kind tag makes the stored type and hash explicit; it does not fix a selection bug.

## Real validation

Command: `python validate_historical_archive.py --root <dir>` (2026-10-05, symbols RELIANCE, TCS).
Output: `historical_archive_real_validation.json`.

| Channel | Source | Date range | Accepted | Classification | Rejected |
| --- | --- | --- | --- | --- | --- |
| Daily bars (RELIANCE, TCS) | Yahoo Finance current download, 10 days | 2026-09-22 to 2026-10-01 | 16 | CURRENT_ONLY_UNVERIFIED | 2 × `IMPOSSIBLE_OHLC` (today's in-progress 2026-10-05 row with no close) |
| Corporate actions (RELIANCE, TCS) | Yahoo actions (dividends, splits) | 1996-05-24 to 2026-07-15 | 127 | CURRENT_ONLY_UNVERIFIED (announcement time unknown) | 0 |
| Filing revisions (RELIANCE, TCS) | NSE integrated filings + iXBRL, 8 filings each | periods ending 2025-09-30 to 2026-06-30 | 20 | VERIFIED_POINT_IN_TIME | 0 |
| Universe | none available | – | 0 | `VERIFIED_MEMBERSHIP_SNAPSHOT_REQUIRED` | – |
| Sector | none available | – | 0 | `HISTORICAL_SECTOR_CLASSIFICATION_UNAVAILABLE` | – |

Totals: VERIFIED_POINT_IN_TIME 20, CURRENT_ONLY_UNVERIFIED 143, REJECTED 2. Six manifests were generated
(one per channel per symbol) and `ArchiveStore.verify()` passed.

Filing revisions are standalone and consolidated Q2 FY2026 through Q1 FY2027 plus FY2026 annual. Availability
is the latest of NSE's `broadcast_Date`, `creation_Date` and `revised_Date` (exchange-local, converted to UTC),
e.g. RELIANCE Q1 FY2027 consolidated published 2026-07-17 14:20:03 UTC, available 14:20:04 UTC. None of the 16
filings carried a `revised_Date`, so all are `ORIGINAL`. The filing documents were retrieved after publication;
the archive trusts that NSE's archived iXBRL document is the one disseminated at broadcast time (stated in
manifest limitations and record warnings).

Yahoo labels every share-count change as a split (RELIANCE's October 2024 1:1 bonus appears as a 2:1 split);
events are stored as Yahoo labelled them, unverified and unreconciled.

`archive_status` at validation time: fundamentals `VERIFIED_POINT_IN_TIME`; bars
`HISTORICAL_BAR_VERSIONS_UNVERIFIED`; sector `HISTORICAL_SECTOR_CLASSIFICATION_UNAVAILABLE`; universe
`VERIFIED_MEMBERSHIP_SNAPSHOT_REQUIRED`.

**This archive does not yet enable real historical backtesting.** Strict replay needs verified bar vintages
and point-in-time membership, which no available source provides.

## Tests

`tests/test_historical_archive.py` (55 tests) covers:
- the 32 required cases, plus validation edge cases;
- replay with corrected bar vintages and fail-closed status for unverified archives;
- persistence: a multi-vintage archive reloaded from storage selects the same vintage, a later vintage does not
  change an earlier replay after reload, legacy plain payloads load unchanged, corruption and unknown kinds
  fail closed, and an offline CLI replay of a persisted multi-vintage bundle gives the same snapshot IDs as the
  in-memory run. An exact-dates case covers vintage A (available 2025-05-01) and vintage B (2025-06-15) of one
  candle: after a reload, T=2025-05-20 uses A, T=2025-07-01 uses B, and no future vintage is visible. Three
  reloads give identical frames, and the frames from before B was added are unchanged;
- byte identity against `fbcfb0d` of `app/technical_v2`, the Decision/risk engines, `app/discovery`,
  `app/forecasting`, `app/valuation`, `app/fundamentals`, `app/data` and `app/backtesting`. In `app/backtesting`,
  `storage.py` and `runner.py` are excluded: they only gained tagged (de)serialization and `load_feature_bundle`.

## Known limitations

- Attestation, not proof: a verified record is only as trustworthy as its `verification_basis`.
- No verified historical market bar source; Yahoo/Angel data stays current-only.
- No historical universe or sector source; both channels are unavailable for verified replay.
- Filing coverage is limited to what NSE's integrated filing API lists (recent filings); older periods and
  revision completeness are not inferred.
- Company financial type stays `UNKNOWN` unless a sourced classification with availability is provided.
- Corporate actions from Yahoo have no announcement clock and are not reconciled.
- Single-writer store; no concurrent ingestion lock.
- `--outcomes` bundles use the same factory, but this package only builds feature bundles; no outcome
  archive is built from the historical archive.

## Remaining work before out-of-sample / walk-forward evaluation and calibration

1. Start a daily forward bar capture (after each session close) so future vintages are genuinely observed
   at capture time; only after enough sessions accumulate can strict replay run on real bars.
2. Acquire a verified historical index-membership source (NSE index change circulars with dissemination
   timestamps) including delistings, to make the universe survivorship-free.
3. Ingest NSE corporate-action announcements with dissemination timestamps and add a verified
   reconciliation step for splits/bonuses before any price/EPS adjustment.
4. Extend filing ingestion backwards (older filings and XBRL revisions) and record company financial type
   with its source.
5. Add a historical sector classification source (e.g. index constituent sector files with publication dates).
6. Run walk-forward evaluation and probability calibration only on windows where every required channel
   reports `VERIFIED_POINT_IN_TIME` in `archive_status`.
