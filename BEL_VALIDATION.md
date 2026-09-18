# BEL announcement validation

## Verified result

The live NSE validation fetched 29 announcements and retained six order catalysts.
Preserving the PDF text-layer order recovered amounts from all six attachments;
the previous geometry-sorted extraction recovered none. The September 17 PDF
was also rendered and visually checked: its press release states Rs.648 crore.

| Announcement date | Extracted value (INR crore) |
| --- | ---: |
| 2026-09-17 | 648 |
| 2026-08-26 | 730 |
| 2026-08-10 | 541 |
| 2026-07-31 | 847 |
| 2026-07-13 | 572 |
| 2026-06-22 | 1081 |

Report: `real_scan_outputs/bel_validation_fixed.json`. Every retained event
contains its attachment URL, SHA-256 and supporting text. The June amount is
consistent between exchange summary and attachment. The other five were
recovered from attachment text. These amounts have not been summed into an
order-book estimate: separate dates alone do not establish non-overlapping
economic exposure.

## Changes

- NSE timestamps without offsets are interpreted as Asia/Kolkata and converted
  to UTC; explicit offsets retain their original instant.
- PDF extraction uses `pymupdf` and preserves text-layer order. PyMuPDF is pinned
  in requirements. No OCR fallback was needed for these six PDFs.
- Attachment metadata distinguishes `VALUE_FOUND` from `VALUE_NOT_FOUND` and
  documents that processing success is not amount verification.
- Catalyst v1.3 caps evidence confidence at weighted source confidence. BEL's
  corrected run has score 100 and evidence confidence 82, not a forecast probability.
- Metadata explicitly labels confidence as heuristic evidence quality and leaves
  prediction probability unset. The new ceiling is a policy, not calibration.
- Deduplication preserves distinct known values even when generic titles match.

## Validation and limitations

Before changes: 569 tests passed; the live benchmark failed because the sandbox
could not access its database cache. The same live benchmark passed when rerun
outside the sandbox. After changes: 576 tests passed with that live test excluded.
Regression coverage includes timestamp conversion, modest repeated evidence,
BEL amount formatting, generic-title distinct orders, missing-value statuses,
and PDF extraction order.

The financial provider again returned FY2026 annual revenue of 27610.11 crore.
This run does not independently establish standalone/consolidated consistency,
financial filing unit correctness, or historical point-in-time availability.
All six retained documents have machine-extracted evidence; only the September
17 attachment was visually reviewed. Cumulative-order overlap, full price/volume
reaction, valuation, multi-stock out-of-sample testing, and paper trading remain
separate validation work. No buy recommendation or prediction accuracy is established.

## Reproduce

From the repository root in PowerShell:

```powershell
.venv\Scripts\python.exe validate_nse_announcements.py BEL
.venv\Scripts\python.exe -m pytest -q --ignore=tests/test_benchmark_integration.py
.venv\Scripts\python.exe -m pytest -q tests/test_benchmark_integration.py
```

Live commands require access to external market-data providers. The attachment
inspection helper is `inspect_bel_attachment.py`; it saves the sample PDF, page
images and both extraction variants under `real_scan_outputs/bel_attachment_audit`.
