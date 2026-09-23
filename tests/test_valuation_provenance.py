from dataclasses import asdict, replace
from datetime import datetime, timezone

import pytest

from app.fundamentals.providers.nse_official import NSEOfficialPayloadFetcher
from app.fundamentals.providers.nse_ixbrl import parse_nse_ixbrl
from app.fundamentals.providers.normalizer import normalize_fundamental_payload
from tests.test_nse_official import HTML, FakeTransport
from app.fundamentals.models import CompanyFinancialType
from app.fundamentals.providers.schemas import RawFinancialPeriod, RawFundamentalPayload
from tests.test_valuation import NOW, evaluate, history


@pytest.mark.parametrize("raw,expected", [
    ({}, None), ({"creation_Date": "21-Apr-2026 10:00:00"}, None),
    ({"broadcast_Date": "21-Apr-2026 10:00:00", "revised_Date": "bad"}, None),
    ({"broadcast_Date": "21-Apr-2026 10:00:00", "creation_Date": "21-Apr-2026 10:00:01"},
     datetime(2026, 4, 21, 4, 30, 1, tzinfo=timezone.utc)),
    ({"broadcast_Date": "21-Apr-2026 10:00:00", "revised_Date": "22-Apr-2026 10:00:00"},
     datetime(2026, 4, 22, 4, 30, tzinfo=timezone.utc)),
])
def test_publication_uses_exchange_clock_and_later_revision(raw, expected):
    assert NSEOfficialPayloadFetcher._publication_time(raw) == expected


def test_board_approval_never_becomes_publication_availability():
    payload = NSEOfficialPayloadFetcher(transport=FakeTransport())("TEST")
    assert payload.source_timestamp is not None  # Existing board time preserved.
    for p in payload.annual + payload.quarterly:
        assert p.metadata["available_at"] is None
        assert p.metadata["historical_snapshot_verified"] is False


def test_official_period_metadata_survives_normalizer():
    class Transport(FakeTransport):
        def list_financial_filings(self, symbol, size=50):
            from dataclasses import replace
            return [replace(super().list_financial_filings(symbol, size)[0], raw={
                "broadcast_Date": "21-Apr-2026 10:00:00"})]
        def fetch_xbrl_html(self, url):
            return HTML.replace("<table>", "<table><tr><td>Date of start of reporting period</td>"
                "<td>01-01-2026</td><td>01-04-2025</td></tr>", 1)
    payload = NSEOfficialPayloadFetcher(transport=Transport())("TEST")
    history = normalize_fundamental_payload(payload)
    for raw, normalized in zip(payload.annual + payload.quarterly, history.annual + history.quarterly):
        assert raw.metadata == normalized.metadata
        assert normalized.metadata["availability_basis"] == "NSE_EXCHANGE_DISCLOSURE"
        assert normalized.metadata["eps_comparable_basis"] is None
        assert normalized.metadata["eps_verified"] is True


@pytest.mark.parametrize("missing", ["-", ""])
def test_missing_eps_cell_never_marks_shifted_ytd_as_verified_quarter(missing):
    html = HTML.replace("<td>2</td>", f"<td>{missing}</td>")
    result = parse_nse_ixbrl(html, "https://example.test/filing")
    assert result.quarterly.metadata["eps_verified"] is False


@pytest.mark.parametrize("kind", list(CompanyFinancialType))
def test_company_type_and_provenance_survive_full_normalization_path(kind):
    original = history()
    raw = RawFundamentalPayload("TEST",
        annual=tuple(RawFinancialPeriod(**asdict(p)) for p in original.annual),
        quarterly=tuple(RawFinancialPeriod(**asdict(p)) for p in original.quarterly),
        source=original.source, company_type=kind,
        company_type_source=original.company_type_source, company_type_available_at=NOW.isoformat())
    normalized = normalize_fundamental_payload(raw)
    assert normalized.company_type is kind
    assert normalized.company_type_source == raw.company_type_source
    assert normalized.company_type_available_at == NOW
    result = evaluate(financials=normalized)
    assert result.company_type is kind
    assert result.decision_eligible is (kind == CompanyFinancialType.GENERAL)


def test_official_provider_never_certifies_general_from_filing_format():
    payload = NSEOfficialPayloadFetcher(transport=FakeTransport())("TEST")
    normalized = normalize_fundamental_payload(payload)
    assert payload.company_type is CompanyFinancialType.UNKNOWN
    assert normalized.company_type is CompanyFinancialType.UNKNOWN
    assert normalized.company_type_source is None and normalized.company_type_available_at is None


@pytest.mark.parametrize("value", [None, "UNRECOGNIZED", "UNKNOWN"])
def test_unknown_raw_type_is_never_promoted_to_general(value):
    payload = NSEOfficialPayloadFetcher(transport=FakeTransport())("TEST")
    normalized = normalize_fundamental_payload(replace(payload, company_type=value))
    assert normalized.company_type is CompanyFinancialType.UNKNOWN


def test_legacy_schema_enum_import_keeps_same_identity():
    from app.fundamentals.providers.schemas import CompanyFinancialType as LegacyType
    assert LegacyType is CompanyFinancialType
