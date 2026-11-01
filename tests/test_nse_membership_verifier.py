"""Tests for NSEOfficialIndexMembershipVerifier and PIT Index Membership Ingestion."""
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from app.backtesting.models import utc
from app.historical_data.membership import (
    AvailabilityBasis,
    Completeness,
    EffectiveBasis,
    EvidenceKind,
    MembershipEvidence,
    MembershipReason,
    SourceCategory,
    TRUSTED_VERIFIERS,
    attest,
    decide,
)
from app.historical_data.nse_membership_verifier import (
    NSEOfficialIndexMembershipVerifier,
    register_nse_verifier,
    unregister_nse_verifier,
)

N50 = tuple(f"STK{i:02d}" for i in range(1, 51))


@pytest.fixture
def nse_verifier():
    verifier = register_nse_verifier()
    yield verifier
    unregister_nse_verifier()


def test_production_trusted_verifiers_still_empty_by_default():
    """Ensure our new module does not auto-populate TRUSTED_VERIFIERS on plain import."""
    cmd = [
        sys.executable,
        "-c",
        "from app.historical_data.membership import TRUSTED_VERIFIERS; print(len(TRUSTED_VERIFIERS))",
    ]
    out = subprocess.check_output(cmd, text=True)
    assert out.strip() == "0"


def test_nse_verifier_json_attestation_success(nse_verifier):
    effective_dt = datetime(2026, 10, 6, 0, 0, tzinfo=timezone.utc)
    available_dt = datetime(2026, 10, 5, 13, 0, tzinfo=timezone.utc)
    doc_payload = {
        "schema": "nse-indices-circular-v1",
        "universe_id": "NSE_NIFTY_50",
        "source": "https://nsearchives.nseindia.com/circulars/NSE_CML_2026_01.pdf",
        "version": "2026-10-06-v1",
        "membership_as_of": effective_dt.isoformat(),
        "available_at": available_dt.isoformat(),
        "symbols": list(N50),
        "delisted_symbols": [N50[-1]],
        "complete": True,
    }
    doc_bytes = json.dumps(doc_payload).encode("utf-8")
    doc_sha = hashlib.sha256(doc_bytes).hexdigest()

    evidence = MembershipEvidence(
        universe_id="NSE_NIFTY_50",
        exchange="NSE",
        source="https://nsearchives.nseindia.com/circulars/NSE_CML_2026_01.pdf",
        source_category=SourceCategory.OFFICIAL_INDEX_CONSTITUENT_FILE,
        evidence_kind=EvidenceKind.HISTORICAL_SOURCE,
        version="2026-10-06-v1",
        symbols=N50,
        membership_as_of=effective_dt,
        effective_basis=EffectiveBasis.OFFICIAL_EFFECTIVE_DATE,
        available_at=available_dt,
        availability_basis=AvailabilityBasis.OFFICIAL_PUBLICATION_TIMESTAMP,
        retrieved_at=datetime(2026, 10, 6, 6, 0, tzinfo=timezone.utc),
        completeness=Completeness.COMPLETE,
        declared_count=50,
        delisted_symbols=(N50[-1],),
        source_document_sha256=doc_sha,
        source_reference="NSE Circular 2026-01",
    )

    attested = attest(nse_verifier.name, evidence, doc_bytes)
    assert attested.attestation is not None
    assert attested.attestation.verifier == nse_verifier.name
    assert attested.attestation.complete is True

    decision = decide(attested)
    assert decision.verified is True
    assert decision.reasons == ()
    assert decision.snapshot is not None
    assert decision.snapshot.verification_status == "VERIFIED_POINT_IN_TIME"
    assert decision.snapshot.survivorship_status == "SURVIVORSHIP_FREE_VERIFIED"
    assert set(decision.snapshot.symbols) == set(N50)


def test_nse_verifier_csv_attestation_success(nse_verifier):
    effective_dt = datetime(2026, 10, 6, 0, 0, tzinfo=timezone.utc)
    available_dt = datetime(2026, 10, 5, 13, 0, tzinfo=timezone.utc)

    csv_header = (
        "# UNIVERSE_ID: NSE_NIFTY_50\n"
        "# SOURCE: https://nsearchives.nseindia.com/content/indices/ind_nifty50list.csv\n"
        "# VERSION: 2026-10-06-v1\n"
        f"# EFFECTIVE_AT: {effective_dt.isoformat()}\n"
        f"# AVAILABLE_AT: {available_dt.isoformat()}\n"
        "# COMPLETE: TRUE\n"
        f"# DELISTED_SYMBOLS: {N50[-1]}\n"
        "Company Name,Industry,Symbol,Series,ISIN Code\n"
    )
    rows = [f"Company {s},IT,{s},EQ,INE{i:09d}" for i, s in enumerate(N50, 1)]
    csv_text = csv_header + "\n".join(rows) + "\n"
    doc_bytes = csv_text.encode("utf-8")
    doc_sha = hashlib.sha256(doc_bytes).hexdigest()

    evidence = MembershipEvidence(
        universe_id="NSE_NIFTY_50",
        exchange="NSE",
        source="https://nsearchives.nseindia.com/content/indices/ind_nifty50list.csv",
        source_category=SourceCategory.OFFICIAL_INDEX_CONSTITUENT_FILE,
        evidence_kind=EvidenceKind.HISTORICAL_SOURCE,
        version="2026-10-06-v1",
        symbols=N50,
        membership_as_of=effective_dt,
        effective_basis=EffectiveBasis.OFFICIAL_EFFECTIVE_DATE,
        available_at=available_dt,
        availability_basis=AvailabilityBasis.OFFICIAL_PUBLICATION_TIMESTAMP,
        retrieved_at=datetime(2026, 10, 6, 6, 0, tzinfo=timezone.utc),
        completeness=Completeness.COMPLETE,
        declared_count=50,
        delisted_symbols=(N50[-1],),
        source_document_sha256=doc_sha,
        source_reference="NSE official CSV download",
    )

    attested = attest(nse_verifier.name, evidence, doc_bytes)
    decision = decide(attested)
    assert decision.verified is True
    assert decision.snapshot.verification_status == "VERIFIED_POINT_IN_TIME"
    assert decision.snapshot.symbols == N50


def test_nse_verifier_rejects_unsupported_schema(nse_verifier):
    doc_payload = {
        "schema": "unsupported-schema-xyz",
        "universe_id": "NSE_NIFTY_50",
        "source": "https://example.com/bogus",
        "version": "v1",
        "membership_as_of": "2026-10-06T00:00:00Z",
        "available_at": "2026-10-05T18:30:00Z",
        "symbols": list(N50),
    }
    doc_bytes = json.dumps(doc_payload).encode("utf-8")
    attestation = nse_verifier.attest(None, doc_bytes)
    assert attestation is None


def test_nse_verifier_rejects_symbol_syntax_violation(nse_verifier):
    doc_payload = {
        "schema": "nse-indices-circular-v1",
        "universe_id": "NSE_NIFTY_50",
        "source": "https://nsearchives.nseindia.com/circ.json",
        "version": "v1",
        "membership_as_of": "2026-10-06T00:00:00Z",
        "available_at": "2026-10-05T18:30:00Z",
        "symbols": ["INFY", "INVALID SYMBOL WITH SPACES!!"],
        "complete": True,
    }
    doc_bytes = json.dumps(doc_payload).encode("utf-8")
    attestation = nse_verifier.attest(None, doc_bytes)
    assert attestation is None


def test_nse_verifier_attestation_mismatch_detected(nse_verifier):
    effective_dt = datetime(2026, 10, 6, 0, 0, tzinfo=timezone.utc)
    available_dt = datetime(2026, 10, 5, 13, 0, tzinfo=timezone.utc)
    doc_payload = {
        "schema": "nse-indices-circular-v1",
        "universe_id": "NSE_NIFTY_50",
        "source": "https://nsearchives.nseindia.com/circ.json",
        "version": "v1",
        "membership_as_of": effective_dt.isoformat(),
        "available_at": available_dt.isoformat(),
        "symbols": list(N50),
        "complete": True,
    }
    doc_bytes = json.dumps(doc_payload).encode("utf-8")

    # Operator claims 50 symbols, but changes the first symbol
    altered_symbols = ("MODIFIED_SYM",) + N50[1:]
    evidence = MembershipEvidence(
        universe_id="NSE_NIFTY_50",
        exchange="NSE",
        source="https://nsearchives.nseindia.com/circ.json",
        source_category=SourceCategory.OFFICIAL_INDEX_CONSTITUENT_FILE,
        evidence_kind=EvidenceKind.HISTORICAL_SOURCE,
        version="v1",
        symbols=altered_symbols,
        membership_as_of=effective_dt,
        effective_basis=EffectiveBasis.OFFICIAL_EFFECTIVE_DATE,
        available_at=available_dt,
        availability_basis=AvailabilityBasis.OFFICIAL_PUBLICATION_TIMESTAMP,
        retrieved_at=datetime(2026, 10, 6, 6, 0, tzinfo=timezone.utc),
        completeness=Completeness.COMPLETE,
        declared_count=50,
        source_document_sha256=hashlib.sha256(doc_bytes).hexdigest(),
        source_reference="Claim with mismatched symbol",
    )

    attested = attest(nse_verifier.name, evidence, doc_bytes)
    decision = decide(attested)
    assert decision.verified is False
    assert MembershipReason.ATTESTATION_MISMATCH in decision.reasons
