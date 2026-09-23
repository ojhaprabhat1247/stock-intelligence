# Valuation Context Engine V1

Baseline: `c08b04d`. Initial V1 started from a clean tree; this safety patch
continues the existing uncommitted V1 tree. No commit or push.

## Safety patch: Decision eligibility and business-type policy

Annual reported P/E remains visible when calculable. Directional eligibility
requires a `ShareBasisReconciliation` attached to the exact `PriceReference`:
its nonempty `basis_id` must match the selected EPS `eps_comparable_basis`,
`source` must be nonempty, and all timestamps must be timezone-aware. The proof
must satisfy `price.as_of <= reconciled_through <= available_at <= evaluation_time`
and must not predate the selected EPS publication. The provider attests that
the attached price and EPS basis include reconciled corporate/share actions
through that price observation; an EPS ID or adjusted-price flag alone is not proof.

Missing, mismatched, future, stale-through or unsourced annual reconciliation
leaves P/E AVAILABLE and may retain an informational business state, but sets
`decision_eligible=false`, score=null and confidence=0, with
`SHARE_BASIS_OR_CORPORATE_ACTION_RECONCILIATION_UNVERIFIED`. Informational coverage
is retained; confidence discounts cannot bypass this gate. The Decision adapter
independently requires eligibility and no ineligibility reasons, and otherwise
emits available=false, score=null, confidence=0, veto=false.

Verified common-basis TTM keeps its existing V1 contract, score and confidence.
If an explicit price reconciliation is supplied with TTM, it must also pass
the compatibility checks. No current provider invents a reconciliation, and
the existing scan integration does not manufacture one.

`CompanyFinancialType` now lives in the core fundamentals model and is re-exported
from the legacy raw schema module. Raw payload -> normalizer -> FundamentalHistory
preserves `company_type`, `company_type_source`, `company_type_available_at`.
Missing/invalid types stay UNKNOWN. Generic interpretation requires GENERAL,
a nonempty classification source and aware classification availability <= evaluation.
Financial publication timestamps are never substituted for classification provenance.

BANK, NBFC, LIFE_INSURANCE, GENERAL_INSURANCE and REIT_INVIT bypass generic context
calculation and interpretation entirely. They may display valid P/E, but state is
UNAVAILABLE, score=null, confidence=0, Decision unavailable, with
`SPECIALIZED_VALUATION_POLICY_REQUIRED:<TYPE>`. UNKNOWN fails with
`COMPANY_FINANCIAL_TYPE_UNKNOWN`; unsourced/future GENERAL fails with
`COMPANY_FINANCIAL_TYPE_UNVERIFIED`. No specialized financial policy was added.

The inspected NSE transport/parser exposes financial filings and consolidated/
standalone nature, not verified business classification. Neither that nature,
the Ind-AS filing format, nor the ticker certifies GENERAL. The official adapter
therefore emits UNKNOWN with absent classification provenance. This intentionally
removes directional valuation coverage until a verified classification source exists.

EPS kind/scope consistency checks remain unchanged. Outputs preserve exact
`eps_scope`; continuing/discontinued or unrecognized scopes additionally carry
`EPS_SCOPE_NOT_VERIFIED_ALL_OPERATIONS`. Scope does not create a second score.

Exact files edited for this safety patch (relative to the uncommitted V1 tree):

- `app/fundamentals/models.py`
- `app/fundamentals/providers/schemas.py`
- `app/fundamentals/providers/normalizer.py`
- `app/fundamentals/providers/nse_official.py`
- `app/valuation/__init__.py`
- `app/valuation/models.py`
- `app/valuation/inputs.py`
- `app/valuation/engine.py`
- `app/valuation/outputs.py`
- `tests/test_valuation.py`
- `tests/test_valuation_integration.py`
- `tests/test_valuation_provenance.py`
- `valuation_real_validation.json` (prior unsafe result explicitly archived/superseded)
- `VALUATION_CONTEXT_V1_REPORT.md`

The existing changes in market_scan_runner.py, nse_ixbrl.py, valuation integration/
policy and validate_valuation.py were preserved without further edits. The user's
valuation_context_v1_audit.zip was not modified.

## What this changes

Adds a provider-independent valuation context engine and populates the existing
Decision VALUATION channel when usable financial and scan-price evidence exists.
Valuation has no execution authority or veto. High P/E does not automatically
reject a stock and low P/E does not automatically make an opportunity.

States: REASONABLE, PREMIUM_JUSTIFIED, STRETCHED, EXTREME_EXPECTATIONS,
VALUE_TRAP_RISK, MIXED_CONTEXT and UNAVAILABLE. MIXED_CONTEXT is an observed
balance of business evidence, not a replacement value for missing data.

## Files created

- `app/valuation/__init__.py`
- `app/valuation/models.py`
- `app/valuation/inputs.py`
- `app/valuation/engine.py`
- `app/valuation/policy.py`
- `app/valuation/outputs.py`
- `app/valuation/integration.py`
- `tests/test_valuation.py`
- `tests/test_valuation_integration.py`
- `tests/test_valuation_provenance.py`
- `validate_valuation.py`
- `valuation_real_validation.json`
- `VALUATION_CONTEXT_V1_REPORT.md`

## Files modified

- `app/analysis/market_scan_runner.py`: enrich valuation after the same-fetch
  fundamental result, before final Decision. Fundamentals-disabled scans expose
  unavailable valuation and do not initiate another fundamentals fetch.
- `app/fundamentals/models.py`: optional FinancialPeriod provenance metadata.
- `app/fundamentals/providers/schemas.py`: corresponding raw-period metadata.
- `app/fundamentals/providers/normalizer.py`: preserve metadata in normalization.
- `app/fundamentals/providers/nse_ixbrl.py`: preserve explicit financial period
  dates, reporting basis, currency, monetary unit, EPS kind/scope and source URL;
  independently verify EPS column alignment while preserving legacy numbers.
- `app/fundamentals/providers/nse_official.py`: preserve exchange disclosure
  availability per period without converting board approval into publication.

## Metrics actually implemented

- P/E = authoritative reference price / positive verified earnings per share.
- Earnings yield = positive verified EPS / reference price * 100.
- The reciprocal yield shares the P/E evidence budget; it is not a second vote.
- Zero/negative EPS gives NOT_MEANINGFUL, value null, no negative P/E score.

P/B remains unavailable: there is no reliable book value per share or verified
share count in the accepted normalized model. EV/EBITDA remains unavailable:
neither enterprise value nor verified market-cap/share data is supplied, even
though some debt/cash/EBITDA fields exist. P/S and FCF yield remain unavailable
without verified market cap/shares. No market cap is inferred from PAT/EPS or
face value. No values are scraped from alternate sites to fill empty metrics.

## Exact TTM and annual methodology

Filter each period by its explicit publication availability and financial dates
before selecting data. Sort chronologically, reject duplicate labels/end dates,
and retain only a contiguous suffix: next start must equal previous end + 1 day.
Quarter durations must be 80-100 days; annual durations 330-370 days. Reject mixed
consolidated/standalone histories. Latest usable quarter must end within 200 days;
latest annual within 550 days. Older comparison periods remain available for
growth calculations only as members of the contiguous eligible history.

TTM EPS sums exactly the latest four eligible sequential discrete quarters.
Every EPS must be finite, explicitly verified, have a consistent BASIC/DILUTED
kind and scope, and carry the same nonempty **verified comparable share-basis ID**.
The provider must establish that basis; V1 does not manufacture one. Missing
quarters/EPS, YTD-length periods, duplicates or incompatible bases cannot create
a TTM denominator. A partial TTM is never annualized or mixed with annual EPS.

EPS depends on weighted-average shares and can be affected by share issues,
splits and other transactions; this motivates requiring comparable EPS basis.
See the primary [IAS 33 overview](https://www.ifrs.org/issued-standards/list-of-standards/ias-33-earnings-per-share/).

The current NSE adapter has no verified share-basis reconciliation, so it does
not certify TTM EPS. If TTM is unavailable, the latest eligible explicitly
reported annual EPS may be used under ANNUAL_REPORTED_FALLBACK. This is reported
annual P/E, **not TTM P/E**. It carries warnings for unavailable TTM, annual basis
and unverified post-filing corporate-action adjustments. Without the explicit
reconciliation contract above it is informational only, with no Decision score.
`ValuationPolicy.annual_fallback=False` disables this fallback.

EPS scope is exposed (for example, basic continuing-operations EPS) rather than
silently claiming all-operations/diluted EPS. Metadata parsing retains blank
cells: neither blank nor '-' quarterly EPS can shift YTD into a verified quarter.
Legacy fundamental numerical outputs are not rewritten by this metadata check.

## Point-in-time safeguards and price ownership

The core engine has no provider calls. Runner integration consumes the existing
record's reference_price and reference_price_source. Closed-session prices must
match last_close and have a Technical V2 completed source-window endpoint.
Open-session prices must match the existing verified live quote and its exchange
timestamp, with the existing 0-30 second freshness window. No fallback to entry
price, arbitrary current price or quote fetch timestamp is permitted. Missing
legacy completion metadata makes valuation unavailable. Price availability must
not exceed evaluation_time; references older than seven days are unavailable.

NSE availability uses the maximum of official broadcast_Date, creation_Date and
revised_Date, interpreted in Asia/Kolkata then converted to UTC. A missing
broadcast clock or malformed present timestamp leaves availability unverified.
The pre-existing board-meeting source_timestamp is preserved for compatibility,
but is never a valuation availability fallback. Period end is never publication.

All financial inputs require available_at <= evaluation_time and nonfuture
period end. Business context is recomputed using only eligible periods; the
service's latest-state FundamentalAnalysis is not consumed as a shortcut. Future
rows cannot change a same-as-of result.

HISTORICAL_REPLAY valuation is always unavailable in V1. Runner historical mode
never calls the current fundamental service, and direct engine historical mode
does not use supplied current financials even when publication dates are old.
Current publication metadata does not establish an archived point-in-time
revision history. No historical price/current EPS series or own-range percentile
is reconstructed.

## Exact interpretation policy

Only verified GENERAL companies enter this policy. All new policy constants and
state scores live in `app/valuation/policy.py`.
Business conditions reuse the existing fundamental calculation functions on the
eligible history, rather than adding fundamental channel scores to valuation.

- Growth: prefer valid same-quarter YoY revenue/PAT growth; otherwise annual YoY.
  Healthy requires both >=10%; rapid both >=20%; either below zero is deterioration.
- Profitability: positive PAT margin with known stable/improving margin trend is
  healthy. Nonpositive margin or a deteriorating known margin trend is weak.
  The existing fundamental margin-direction tolerance is 0.5 percentage points.
- Cash flow: healthy means CFO >0, CFO/PAT >=0.8 and FCF >=0. Weak means CFO <=0,
  CFO/PAT <0.5 or FCF <0. Nonpositive CFO can establish weakness even when capex is
  absent; positive cash-flow health needs all supporting values.
- Capital: healthy means D/E between 0 and 1 and interest coverage >=3, without
  impaired equity. Stress means nonpositive equity, negative D/E, D/E >=2 or
  interest coverage <1.5. Missing metrics do not imply healthy capital.
- At least two observed business-context dimensions are needed to interpret P/E.
  A lone P/E remains a displayed metric with an unavailable directional score.

Rules apply in this order:

| Condition | State | Raw score |
|---|---|---:|
| Insufficient metrics/context | UNAVAILABLE | null |
| P/E <=15, deteriorating growth, plus weak cash flow or stressed capital | VALUE_TRAP_RISK | 20 |
| P/E >=100, with sufficient business context | EXTREME_EXPECTATIONS | 20 |
| 30 < P/E <100, rapid growth, healthy margins, cash flow and capital | PREMIUM_JUSTIFIED | 60 |
| P/E >30 with >=2 weak business dimensions, or P/E >60 without full premium justification | STRETCHED | 30 |
| P/E <=30, healthy growth, no observed weaknesses, healthy cash flow or capital | REASONABLE | 65 |
| Other sufficiently observed combinations | MIXED_CONTEXT | 50 |

Negative FCF alone does not establish a value trap. Very high multiples remain
visible even with healthy business evidence. None of these states is a trading
instruction or veto. Thresholds are deterministic research heuristics, not
sector-calibrated fair-value estimates or forecast probabilities.

## Coverage, confidence and missing data

Fixed metric budgets: P/E 40, P/B 15, EV/EBITDA 15, P/S 10, FCF yield 20.
Missing metric budgets are not redistributed. Earnings yield adds zero budget.
Coverage = 0.6 * available metric budget + 0.4 * observed business dimensions/4*100.
With only P/E and all four context dimensions, coverage is 64%.
Confidence = coverage * 0.85 for verified comparable TTM, or *0.70 for an explicitly
reconciled, eligible annual fallback. Every ineligible path has zero confidence.
Eligible annual confidence caps at 44.8%; unreconciled annual confidence is zero.
For unsupported business types only the metric coverage (currently 24%) remains.
Raw score, confidence
and coverage remain distinct. No input => no fake neutral score.

Missing shares, cash, debt, EPS, quarters or peer data do not crash the scan.
Loss-making/new companies keep their existing discovery eligibility. Malformed
enrichment is isolated, with a safe error class rather than raw provider errors.

Peer and own-history comparisons remain explicitly unavailable. A context-only
ValuationComparisonProvider protocol reserves a future boundary for provenance,
as-of eligibility, UNKNOWN-sector exclusion and minimum peer count (10). There
is no peer source, percentile calculation or runtime peer vote in V1.

## Decision and Discovery integration

Enrichment runs after the scan's existing price and same-fetch fundamental
result are available and before final Decision evaluation. No Technical V2 or
Decision scoring file was changed. Reserved valuation weights remain SHORT_TERM
0.00, MEDIUM_TERM 0.02, LONG_TERM 0.10. Populating that existing channel can affect
medium/long forecasts under the existing rules; it does not change authority.

Valuation evidence always has veto=false. Technical/risk execution gates remain
authoritative. Fundamental dimensions only condition multiple interpretation;
their scores are not summed into another Fundamental vote. Discovery keeps six
families and all lane weights unchanged. Sector Rotation remains unchanged
inside its existing SECTOR_RS context ownership.

## Real-data validation: prior result superseded

The prior RELIANCE public Yahoo/NSE result below predates the safety fixes and
is not evidence of current Decision eligibility. It is preserved only as
`superseded_pre_fix_snapshot` in `valuation_real_validation.json`.
The current validation refresh was attempted: sandbox network failed, then an
approved-network retry exited with `RuntimeError: Reference acquisition blocked`.
No fresh real-data valuation or full scan is claimed for this patch. Deterministic
tests verify display preservation and blocked Decision contribution.

- Reference price: INR 1,248.00, LAST_CLOSE; price as-of 2026-09-23 10:00 UTC.
- Reported annual basic continuing-operations EPS: INR 59.69.
- P/E: 20.9080247948; earnings yield: 4.7828525641%.
- EPS financial period: FY2026, 2025-04-01 through 2026-03-31.
- EPS available_at: 2026-04-24 17:27:14 UTC.
- Latest eligible context disclosure: 2026-07-17 14:20:04 UTC.
- Basis: ANNUAL_REPORTED_FALLBACK; TTM share comparability unavailable.
- Prior unsafe state: MIXED_CONTEXT; score 50.0; confidence 44.8%; coverage 64.0%.
  These values are superseded. With this patch the current official adapter's
  UNKNOWN business type prevents generic interpretation, and unreconciled annual
  EPS cannot supply directional evidence.
- Quarter YoY revenue growth 25.4122%, PAT growth -25.0318%; positive cash
  generation and acceptable observed capital metrics produce mixed context.
- P/B, EV/EBITDA, P/S and FCF yield unavailable for the denominator/share/market-cap
  reasons above. Peer comparison and historical own-range unavailable.
- Warnings: TTM_EPS_SHARE_BASIS_UNVERIFIED, ANNUAL_EPS_IS_NOT_TTM,
  POST_FILING_CORPORATE_ACTION_ADJUSTMENTS_UNVERIFIED,
  HEURISTIC_POLICY_NOT_CALIBRATED.
- Source: NSE_OFFICIAL_FILINGS; exact EPS source:
  [NSE RELIANCE annual filing](https://nsearchives.nseindia.com/corporate/ixbrl/INTEGRATED_FILING_INDAS_152826_24042026225714_iXBRL_WEB.html).

Important validation scope: the actual full scan was attempted first. Its existing
calendar safeguard rejected Yahoo's one-year history at 2026-01-15, and a six-month
attempt at 2026-04-01. Those checks were not relaxed and those attempts are not
reported as successful scans. The successful reference-only valuation validator
uses the existing acquisition path, validates the latest two candles with the
same completion/calendar rules, then uses the existing reference-price function.
It does not produce a Technical V2 setup or an execution decision. Runner wiring
is independently covered by deterministic integration tests. Output existence
does not establish valuation correctness, a profitable strategy or production
readiness of the full live scanner.

## Tests and checks

- Valuation tests: **131 passed** (91 engine, 19 integration, 21 provenance).
- `tests/test_fundamental*.py`: **42 passed**.
- `tests/test_discovery*.py`: **42 passed**.
- `tests/test_technical_v2*.py`: **78 passed**.
- Decision/runner/sector group: **212 passed**. Exact files:
  test_decision_engine.py, test_decision_precision.py, test_fixed_weight_scoring.py,
  test_market_scan_runner.py, test_market_scan_fundamental_integration.py,
  test_discovery_runner_integration.py, test_live_scan_safety.py,
  test_broad_market_scan.py, test_sector_rotation.py.
- Full suite: **1429 passed in 113.23s (0:01:53)**, no skips or failures.
- `python -m compileall app -q`: passed, exit 0.
- `git diff --check`: passed, exit 0 (existing runner LF/CRLF notice only).
- `git status --short`: inventory below; existing uncommitted work preserved.

Full suite uses approved public-network access for its existing live benchmark
test, plus yfinance's supported temporary writable cache:

```powershell
.\.venv\Scripts\python.exe -c "import tempfile, yfinance, pytest; yfinance.set_tz_cache_location(tempfile.mkdtemp(prefix='stock-intelligence-yf-')); raise SystemExit(pytest.main(['-q']))"
```

## Remaining production limitations

No archived financial revisions, reconciled share/corporate-action basis,
verified share count, peer dataset or own-history valuation observations.
Annual EPS can be stale relative to current growth or corporate actions; its
fallback status is explicit and unreconciled values cannot influence Decision.
The current NSE adapter also lacks verified business classification. Financial model/schema
coverage and existing parser semantics are inherited; sector-specific bank,
NBFC and insurer valuation policies are not implemented. Thresholds and
confidence are uncalibrated. Full price-history/calendar reconciliation and
walk-forward/out-of-sample evaluation remain separate production work.

Technical V2 behavior changed: **NO**.
Decision Engine weights changed: **NO**.
Discovery V1 weights changed: **NO**.
Unreconciled annual EPS can affect Decision valuation score: **NO**.
Banks/NBFC/insurers use generic valuation policy: **NO**.
Valuation uses future data in historical replay: **NO** (historical valuation unavailable).
Peer-relative valuation coverage complete: **NO**.
Historical own-range valuation implemented: **NO**.

## Working-tree inventory

```text
 M app/analysis/market_scan_runner.py
 M app/fundamentals/models.py
 M app/fundamentals/providers/normalizer.py
 M app/fundamentals/providers/nse_ixbrl.py
 M app/fundamentals/providers/nse_official.py
 M app/fundamentals/providers/schemas.py
?? VALUATION_CONTEXT_V1_REPORT.md
?? app/valuation/
?? tests/test_valuation.py
?? tests/test_valuation_integration.py
?? tests/test_valuation_provenance.py
?? validate_valuation.py
?? valuation_context_v1_audit.zip
?? valuation_real_validation.json
```
