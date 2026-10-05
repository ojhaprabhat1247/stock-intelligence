"""Historical Sector Classification / Sector PIT V1: trust boundary, clocks, schemes, revisions, replay, status."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import subprocess

import pytest

from app.backtesting.archives import ArchiveError
from app.backtesting.models import utc
from app.data.universe.sectors import ConfiguredSectorProvider
from app.historical_data import ArchiveStore
from app.historical_data.backtesting_adapter import archive_status, build_feature_archive
from app.historical_data.membership import AvailabilityBasis as A
from app.historical_data.models import HistoricalSectorSnapshot, Reason, RecordType, VerificationStatus
from app.historical_data.sector_archive import AMBIGUOUS_SCHEME, AMBIGUOUS_SECTOR, SectorArchive
from app.historical_data.sector_evidence import (
    TRUSTED_VERIFIERS, AttestedSectorEvidence, HistoricalSectorEvidence, SectorEvidenceError,
    SectorEvidenceKind as K, SectorReason as R, SectorSourceCategory as C, TrustedSectorAttestation, attest,
    current_classification_records, decide, register_trusted_verifier, unregister_trusted_verifier)
from app.historical_data.sector_ingest import (
    EXIT_CORRUPT, EXIT_NOT_REPLAYABLE, EXIT_REJECTED, ingest_current_classifications, ingest_evidence, load_receipt,
    load_receipts, main, parse_args)
from app.historical_data.sector_status import sector_status
from app.historical_data.store import ArchiveCorruptionError

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "d298ab7"
NOW = datetime(2026, 10, 6, 6, 0, tzinfo=timezone.utc)
SYM = "ABC"
DOCS = {}
IST = timezone(timedelta(hours=5, minutes=30))


class TrustedFixtureSectorVerifier:
    """Test-only trusted verifier: every fact comes from the document bytes, never from evidence claims."""
    name = "TEST_FIXTURE_SECTOR_VERIFIER"
    version = "fixture-1"

    def attest(self, evidence, document):
        return dict(json.loads(document), source_type="TEST_FIXTURE_OFFICIAL_CLASSIFICATION", basis="TEST_FIXTURE_DOCUMENT")


@pytest.fixture(autouse=True)
def trusted_fixture_verifier():
    register_trusted_verifier(TrustedFixtureSectorVerifier())
    yield
    unregister_trusted_verifier(TrustedFixtureSectorVerifier.name)


@pytest.fixture
def root(tmp_path):
    return tmp_path / "archive"


def at(text):
    text = text + "T00:00:00" if len(text) == 10 else text
    return utc(datetime.fromisoformat(text if "+" in text else text + "+05:30"))


def ev(sector="BANKS", *, symbol=SYM, scheme="NSE_INDEX_SECTOR", valid_from="2024-01-01", valid_until=None,
       benchmark="NIFTY_BANK", published="2023-12-15T18:00:00+05:30", basis=A.OFFICIAL_PUBLICATION_TIMESTAMP,
       version="v1", source="NSE_INDICES", category=C.OFFICIAL_INDEX_PROVIDER_FILE, retrieved=NOW - timedelta(hours=1),
       revision_of=None, doc=None, **changes):
    """Evidence plus a fixture source document whose facts match the claims unless ``doc`` overrides them."""
    def parse(value):
        if value is None or len(value) == 10:
            return None if value is None else datetime.fromisoformat(value).date()
        return datetime.fromisoformat(value)
    values = dict(source_reference="https://www.niftyindices.com/fake-classification.pdf",
                  source_document_id="classification.pdf", source_document_sha256="ab" * 32)
    values.update(changes)
    evidence = HistoricalSectorEvidence(symbol, "NSE", scheme, sector, source, category, K.HISTORICAL_SOURCE, version,
                                        retrieved, valid_from=parse(valid_from), valid_until=parse(valid_until),
                                        sector_name=sector.title(), benchmark=benchmark, available_at=parse(published),
                                        availability_basis=basis, revision_of=revision_of, **values)
    facts = {"symbol": symbol, "exchange": "NSE", "scheme": scheme, "sector_id": sector, "sector_name": sector.title(),
             "benchmark": benchmark, "source": source, "version": version, "valid_from": valid_from,
             "valid_until": valid_until, "available_at": published, "availability_basis": basis.value,
             "revision_of": revision_of}
    facts.update(doc or {})
    document = json.dumps(facts, sort_keys=True).encode()
    digest = hashlib.sha256(document).hexdigest()
    DOCS[digest] = document
    return replace(evidence, source_document_sha256=digest)


def trusted(evidence):
    return attest(TrustedFixtureSectorVerifier.name, evidence, DOCS[evidence.source_document_sha256])


def ingest(root, *items, verify=True, **options):
    options.setdefault("now", NOW)
    items = [trusted(i) if verify and isinstance(i, HistoricalSectorEvidence) else i for i in items]
    return ingest_evidence(root, items, **options)


def outcomes(receipt):
    return [(r["outcome"], r["reason"]) for r in receipt["results"]]


def archive(root):
    return SectorArchive(ArchiveStore(root))


def snap(sector, valid_from, available, *, version, source="DIRECT", benchmark="NIFTY_BANK", valid_until=None, **prov):
    """A verified record written directly to the archive, bypassing the evidence planner (defence-in-depth tests)."""
    return HistoricalSectorSnapshot(SYM, "NSE", source, "NSE_INDEX_SECTOR", version, sector, at(valid_from),
                                    VerificationStatus.VERIFIED_POINT_IN_TIME, benchmark=benchmark,
                                    observed_at=at(available), available_at=at(available), valid_until=valid_until,
                                    provenance_json={"verification_basis": "TEST_DIRECT", **prov})


def direct(root, *records):
    store = ArchiveStore(root)
    for record in records:
        result = SectorArchive(store).ingest([record], source=record.source, now=NOW)
        assert result.accepted, result.rejected


def reclassified(root, *, fin_published="2025-04-10T18:00:00+05:30", fin_benchmark="NIFTY_FIN_SERVICE"):
    receipt, code = ingest(root, ev(), ev("FINANCIAL_SERVICES", valid_from="2025-04-01", published=fin_published,
                                         benchmark=fin_benchmark, version="v2"))
    assert code == 0, outcomes(receipt)
    return archive(root)


# ---- 1-2 current configuration stays current-only -------------------------------------------------------------

def test_current_project_config_is_current_only_and_never_replayable(root):
    current = ConfiguredSectorProvider().classify("TCS", evaluation_time=NOW)
    receipt, code = ingest_current_classifications(root, [current], now=NOW)
    assert code == EXIT_NOT_REPLAYABLE and outcomes(receipt) == [("ARCHIVED_CURRENT_ONLY", None)]
    (record,) = archive(root).snapshots("TCS")
    assert record.verification_status == VerificationStatus.CURRENT_ONLY_UNVERIFIED
    assert record.scheme == "PROJECT_SECTOR_CONFIG" and "CURRENT_CLASSIFICATION_NOT_HISTORICAL" in record.warnings
    assert record.valid_from == record.available_at == NOW
    with pytest.raises(ArchiveError, match=Reason.SECTOR_UNAVAILABLE):
        archive(root).classification_as_of("TCS", NOW + timedelta(days=1))
    assert archive(root).feature_payloads(["TCS"], until=NOW + timedelta(days=1)) == ()


def test_current_project_config_rerun_is_a_new_observation_not_a_conflict(root):
    current = ConfiguredSectorProvider().classify("TCS", evaluation_time=NOW)
    ingest_current_classifications(root, [current], now=NOW)
    _, code = ingest_current_classifications(root, [current], now=NOW + timedelta(days=1))
    assert code == EXIT_NOT_REPLAYABLE
    assert [r.valid_from for r in archive(root).snapshots("TCS")] == [NOW, NOW + timedelta(days=1)]


def test_current_classification_cannot_be_backdated(root):
    current = ConfiguredSectorProvider().classify("TCS", evaluation_time=NOW)
    (record,) = current_classification_records([current], observed_at=NOW)
    assert record.valid_from == NOW and not record.is_verified
    backdated = HistoricalSectorEvidence("TCS", "NSE", "PROJECT_SECTOR_CONFIG", "IT", "PROJECT_SECTOR_CONFIG",
                                         C.PROJECT_CONFIG, K.CURRENT_SNAPSHOT, "cfg", NOW, valid_from=at("2020-01-01"))
    with pytest.raises(SectorEvidenceError, match=R.CURRENT_SNAPSHOT_BACKDATED):
        decide(backdated, now=NOW)
    as_history = replace(ev(), source_category=C.PROJECT_CONFIG)
    with pytest.raises(SectorEvidenceError, match=R.CURRENT_SOURCE_NOT_HISTORICAL):
        decide(trusted(as_history), now=NOW)
    with pytest.raises(SectorEvidenceError, match=R.CURRENT_SOURCE_NOT_HISTORICAL):
        decide(trusted(ev(scheme="PROJECT_SECTOR_CONFIG")), now=NOW)


# ---- 3-14 trust boundary and clocks ---------------------------------------------------------------------------

def write_csv(tmp_path, text="symbol,sector_id,sector_name,benchmark,valid_from\nABC,BANKS,Banks,NIFTY_BANK,2024-01-01\n"):
    path = tmp_path / "sectors.csv"
    path.write_text(text)
    return path


OFFICIAL_CLAIMS = ["--scheme", "NSE_INDEX_SECTOR", "--source", "NSE_INDICES", "--source-category",
                   "OFFICIAL_INDEX_PROVIDER_FILE", "--source-reference", "https://www.niftyindices.com/notice.pdf",
                   "--version", "2024-01", "--publication-date", "2023-12-15"]


def test_generic_local_csv_cannot_create_verified_sector(tmp_path, root, capsys):
    path = write_csv(tmp_path)
    code = main(["--archive-root", str(root), "--source-file", str(path), *OFFICIAL_CLAIMS])
    output = json.loads(capsys.readouterr().out)
    assert code == EXIT_REJECTED
    assert outcomes(output) == [("REJECTED", R.TRUSTED_VERIFIER_ATTESTATION_REQUIRED)]
    assert archive(root).snapshots(SYM) == []
    code = main(["--archive-root", str(root), "--source-file", str(path), *OFFICIAL_CLAIMS, "--record-unverified"])
    assert code == EXIT_NOT_REPLAYABLE
    (record,) = archive(root).snapshots(SYM)
    assert record.verification_status == VerificationStatus.UNVERIFIED
    assert record.available_at is None and record.observed_at is None and record.benchmark is None
    assert record.provenance["claimed_benchmark"] == "NIFTY_BANK"


def test_generic_json_cannot_create_verified_sector(tmp_path, root, capsys):
    path = tmp_path / "sectors.json"
    path.write_text(json.dumps({"schema": "historical-sector-source-v1", "scheme": "NSE_INDEX_SECTOR",
                                "source": "NSE_INDICES", "source_category": "OFFICIAL_INDEX_PROVIDER_FILE",
                                "source_reference": "https://www.niftyindices.com/x.pdf", "version": "j1",
                                "published_at": "2023-12-15T18:00:00+05:30",
                                "rows": [{"symbol": "ABC", "sector_id": "BANKS", "valid_from": "2024-01-01"}]}))
    assert main(["--archive-root", str(root), "--source-file", str(path)]) == EXIT_REJECTED
    path.write_text(path.read_text().replace('"rows"', '"verifier": "x", "rows"'))
    assert main(["--archive-root", str(root), "--source-file", str(path)]) == EXIT_REJECTED
    assert "unknown keys" in capsys.readouterr().out


def test_fake_official_url_cannot_verify():
    decision = decide(ev(source_reference="https://www.nseindia.com/official.pdf"), now=NOW)
    assert not decision.verified and R.TRUSTED_VERIFIER_ATTESTATION_REQUIRED in decision.reasons


def test_fake_source_category_cannot_verify():
    for category in (C.USER_SUPPLIED, C.ARCHIVED_OFFICIAL_FILE_CAPTURE, C.THIRD_PARTY_DATASET):
        decision = decide(trusted(ev(category=category)), now=NOW)
        assert not decision.verified and R.SOURCE_NOT_OFFICIAL_HISTORICAL in decision.reasons


def test_trusted_fixture_verifier_creates_verified_historical_sector(root):
    receipt, code = ingest(root, ev())
    assert code == 0 and outcomes(receipt) == [("ARCHIVED_VERIFIED", None)]
    (record,) = archive(root).snapshots(SYM)
    assert record.is_verified and record.sector_id == "BANKS" and record.benchmark == "NIFTY_BANK"
    assert record.provenance["verifier"] == TrustedFixtureSectorVerifier.name
    assert record.provenance["source_document_sha256"] == hashlib.sha256(DOCS[record.provenance["source_document_sha256"]]).hexdigest()


def test_production_verifier_registry_is_empty():
    assert set(TRUSTED_VERIFIERS) == {TrustedFixtureSectorVerifier.name}
    source = (ROOT / "app/historical_data/sector_evidence.py").read_text()
    assert "TRUSTED_VERIFIERS = {}" in source
    hits = subprocess.run(["git", "grep", "-l", "register_trusted_verifier(", "--", "app"], cwd=ROOT,
                          capture_output=True, text=True).stdout.split()
    assert all(not h.startswith("app/historical_data/sector") or h.endswith("sector_evidence.py") for h in hits)


def test_unregistered_attestation_rejected():
    evidence = ev()
    forged = TrustedSectorAttestation("FORGED", "1", "OFFICIAL", SYM, "NSE", "NSE_INDEX_SECTOR", "BANKS", None,
                                      "NIFTY_BANK", "NSE_INDICES", "v1", evidence.source_document_sha256,
                                      evidence.valid_from, None, evidence.available_at, None, "forged")
    decision = decide(AttestedSectorEvidence(evidence, forged), now=NOW)
    assert not decision.verified and decision.reasons[-1] == R.UNTRUSTED_ATTESTATION
    with pytest.raises(SectorEvidenceError, match=R.UNTRUSTED_VERIFIER):
        attest("NOT_REGISTERED", evidence, DOCS[evidence.source_document_sha256])


def test_verifier_source_hash_or_fact_mismatch_rejected():
    evidence = ev()
    wrong_hash = replace(evidence, source_document_sha256="cd" * 32)
    decision = decide(attest(TrustedFixtureSectorVerifier.name, wrong_hash, DOCS[evidence.source_document_sha256]), now=NOW)
    assert R.ATTESTATION_MISMATCH in decision.reasons and not decision.verified
    for override in ({"sector_id": "IT"}, {"symbol": "XYZ"}, {"scheme": "GICS"}, {"valid_from": "2024-02-01"},
                     {"available_at": "2023-12-01T18:00:00+05:30"}, {"benchmark": "NIFTY_PSU_BANK"}):
        decision = decide(trusted(ev(doc=override)), now=NOW)
        assert not decision.verified and R.ATTESTATION_MISMATCH in decision.reasons, override


def test_missing_publication_proof_is_not_verified():
    decision = decide(trusted(ev(doc={"available_at": None})), now=NOW)
    assert not decision.verified and R.PUBLICATION_AVAILABILITY_UNVERIFIED in decision.reasons
    decision = decide(trusted(ev(published=None, basis=A.UNKNOWN)), now=NOW)
    assert not decision.verified and R.PUBLICATION_AVAILABILITY_UNVERIFIED in decision.reasons


def test_missing_valid_from_proof_is_not_verified():
    decision = decide(trusted(ev(doc={"valid_from": None})), now=NOW)
    assert not decision.verified and R.VALID_FROM_UNVERIFIED in decision.reasons
    with pytest.raises(SectorEvidenceError, match=R.MISSING_VALID_FROM):
        decide(trusted(ev(valid_from=None)), now=NOW)


def test_retrieved_at_never_becomes_availability(root):
    retrieved = at("2024-03-01T10:00:00")
    unproven = ev(published=None, basis=A.RETRIEVAL_TIME_ONLY, retrieved=retrieved, doc={"available_at": None})
    decision = decide(trusted(unproven), now=NOW)
    assert not decision.verified and decision.snapshot.available_at is None
    ingest(root, ev(retrieved=retrieved))
    (record,) = archive(root).snapshots(SYM)
    assert record.available_at == at("2023-12-15T18:00:00") != retrieved
    assert "retrieved_at" not in json.dumps(record.provenance)
    assert load_receipts(root)[0]["results"][0]["retrieved_at"] == retrieved.isoformat()


def test_ingestion_time_never_becomes_availability(root):
    ingest(root, ev(), now=NOW)
    (record,) = archive(root).snapshots(SYM)
    assert record.ingested_at == NOW and record.available_at != record.ingested_at


def test_valid_from_never_automatically_becomes_availability(root):
    decision = decide(trusted(ev(published=None, basis=A.UNKNOWN, doc={"available_at": None})), now=NOW)
    assert not decision.verified and decision.snapshot.available_at is None
    ingest(root, ev(valid_from="2024-01-01", published="2024-02-01T18:00:00+05:30"))
    (record,) = archive(root).snapshots(SYM)
    assert record.valid_from == at("2024-01-01T00:00:00") and record.available_at == at("2024-02-01T18:00:00")


def test_date_only_publication_uses_conservative_ist_end_of_day(root):
    ingest(root, ev(published="2023-12-15", basis=A.OFFICIAL_PUBLICATION_DATE))
    (record,) = archive(root).snapshots(SYM)
    assert record.available_at == datetime(2023, 12, 15, 23, 59, 59, 999999, tzinfo=IST)
    assert record.valid_from == datetime(2024, 1, 1, tzinfo=IST)


# ---- 15-19 causal visibility and reclassification -------------------------------------------------------------

def test_classification_unavailable_before_availability(root):
    ingest(root, ev(published="2024-02-01T18:00:00+05:30"))
    with pytest.raises(ArchiveError, match=Reason.SECTOR_UNAVAILABLE):
        archive(root).classification_as_of(SYM, at("2024-01-15T12:00:00"))
    assert archive(root).classification_as_of(SYM, at("2024-02-01T18:00:00")).sector_id == "BANKS"


def test_sector_change_invisible_before_its_publication(root):
    sectors = reclassified(root)
    assert sectors.classification_as_of(SYM, at("2025-04-05T12:00:00")).sector_id == "BANKS"


def test_old_sector_used_before_causal_change(root):
    sectors = reclassified(root, fin_published="2025-03-01T18:00:00+05:30")
    assert sectors.classification_as_of(SYM, at("2025-03-31T15:30:00")).sector_id == "BANKS"


def test_new_sector_used_after_causal_change(root):
    sectors = reclassified(root, fin_published="2025-03-01T18:00:00+05:30")
    chosen = sectors.classification_as_of(SYM, at("2025-04-01T00:00:00"))
    assert (chosen.sector_id, chosen.benchmark) == ("FINANCIAL_SERVICES", "NIFTY_FIN_SERVICE")
    late = reclassified(root.parent / "late")
    assert late.classification_as_of(SYM, at("2025-04-11T00:00:00")).sector_id == "FINANCIAL_SERVICES"


def test_current_sector_mapping_cannot_satisfy_historical_replay(root):
    current = ConfiguredSectorProvider().classify("TCS", evaluation_time=NOW)
    ingest_current_classifications(root, [current], now=NOW)
    store = ArchiveStore(root)
    features = build_feature_archive(store, ["TCS"], sectors_until=NOW + timedelta(days=2))
    assert features.historical_sector("TCS", NOW + timedelta(days=1))["sector_id"] == "UNKNOWN"
    assert archive_status(store, ["TCS"], NOW + timedelta(days=1))["TCS"]["sector"] == Reason.SECTOR_UNAVAILABLE


# ---- 20-21 scheme isolation -----------------------------------------------------------------------------------

def test_scheme_mismatch_fails(root):
    ingest(root, ev(scheme="GICS", sector="FINANCIALS", benchmark=None))
    sectors = archive(root)
    with pytest.raises(ArchiveError, match=Reason.SECTOR_UNAVAILABLE):
        sectors.classification_as_of(SYM, at("2024-06-01T00:00:00"), scheme="NSE_INDEX_SECTOR")
    assert sectors.classification_as_of(SYM, at("2024-06-01T00:00:00"), scheme="GICS").sector_id == "FINANCIALS"
    with pytest.raises(SectorEvidenceError, match=R.UNKNOWN_SCHEME):
        ev(scheme="MADE_UP_SCHEME")


def test_gics_cannot_satisfy_nse_index_sector_and_mixed_schemes_fail_closed(root):
    ingest(root, ev(), ev(scheme="GICS", sector="FINANCIALS", benchmark="SP_FINANCIALS", version="g1"))
    sectors, T = archive(root), at("2024-06-01T00:00:00")
    assert sectors.classification_as_of(SYM, T, scheme="NSE_INDEX_SECTOR").sector_id == "BANKS"
    assert sectors.classification_as_of(SYM, T, scheme="GICS").sector_id == "FINANCIALS"
    with pytest.raises(ArchiveError, match=AMBIGUOUS_SCHEME):
        sectors.classification_as_of(SYM, T)
    assert {s["state"] for s in sectors.timeline(SYM, until=T)} >= {AMBIGUOUS_SCHEME}
    with pytest.raises(ArchiveError, match=AMBIGUOUS_SCHEME):
        sectors.feature_payloads([SYM], until=T)
    payloads = sectors.feature_payloads([SYM], until=T, scheme="NSE_INDEX_SECTOR")
    assert {p["sector_id"] for p in payloads} == {"BANKS"}


def test_custom_scheme_is_never_verifiable():
    decision = decide(trusted(ev(scheme="CUSTOM_THEMES")), now=NOW)
    assert not decision.verified and R.SCHEME_NOT_VERIFIABLE in decision.reasons


# ---- 22-27 duplicates, conflicts, revisions, intervals --------------------------------------------------------

def test_same_identity_and_identical_content_is_duplicate(root):
    ingest(root, ev())
    receipt, code = ingest(root, ev())
    assert code == 0 and outcomes(receipt) == [("DUPLICATE_VERIFIED", None)]
    assert len(archive(root).snapshots(SYM)) == 1


def test_same_identity_different_sector_is_conflict(root):
    ingest(root, ev())
    receipt, code = ingest(root, ev("FINANCIAL_SERVICES"))
    assert code == EXIT_REJECTED and outcomes(receipt) == [("CONFLICT", Reason.DUPLICATE_IDENTITY_CONFLICT)]
    assert [s.sector_id for s in archive(root).snapshots(SYM)] == ["BANKS"]


def test_later_explicit_correction_is_preserved_and_causal(root):
    ingest(root, ev())
    receipt, code = ingest(root, ev("FINANCIAL_SERVICES", version="v2", revision_of="v1",
                                    published="2024-06-01T18:00:00+05:30", benchmark="NIFTY_FIN_SERVICE"))
    assert code == 0, outcomes(receipt)
    sectors = archive(root)
    assert len(sectors.snapshots(SYM)) == 2
    assert sectors.classification_as_of(SYM, at("2024-03-01T00:00:00")).sector_id == "BANKS"
    assert sectors.classification_as_of(SYM, at("2024-06-02T00:00:00")).sector_id == "FINANCIAL_SERVICES"


def test_invalid_corrections_are_conflicts(root):
    ingest(root, ev(published="2024-01-10T18:00:00+05:30"))
    missing = ev("IT", version="v2", revision_of="nope", published="2024-06-01T18:00:00+05:30")
    earlier = ev("IT", version="v3", revision_of="v1", published="2024-01-05T18:00:00+05:30")
    assert outcomes(ingest(root, missing)[0]) == [("CONFLICT", R.REVISION_TARGET_MISSING)]
    assert outcomes(ingest(root, earlier)[0]) == [("CONFLICT", R.REVISION_ORDER_INVALID)]


def test_correction_moving_reclassification_later_withdraws_original(root):
    ingest(root, ev(), ev("FINANCIAL_SERVICES", valid_from="2025-04-01", published="2025-03-01T18:00:00+05:30",
                          version="v2", benchmark="NIFTY_FIN_SERVICE"))
    ingest(root, ev("FINANCIAL_SERVICES", valid_from="2025-06-01", published="2025-03-20T18:00:00+05:30",
                    version="v3", revision_of="v2", benchmark="NIFTY_FIN_SERVICE"))
    sectors = archive(root)
    assert sectors.classification_as_of(SYM, at("2025-04-10T00:00:00")).sector_id == "BANKS"
    assert sectors.classification_as_of(SYM, at("2025-06-01T00:00:00")).version == "v3"


def test_overlapping_unexplained_classifications_fail_closed(root):
    ingest(root, ev())
    receipt, code = ingest(root, ev("FINANCIAL_SERVICES", source="OTHER_OFFICIAL", valid_from="2023-06-01",
                                    published="2024-06-01T18:00:00+05:30"))
    assert code == EXIT_REJECTED and outcomes(receipt) == [("CONFLICT", AMBIGUOUS_SECTOR)]
    # Defence in depth: bypass the planner and write the overlap directly.
    direct(root, snap("FINANCIAL_SERVICES", "2023-06-01T00:00:00", "2024-06-01T18:00:00", version="x1"))
    sectors, store = archive(root), ArchiveStore(root)
    with pytest.raises(ArchiveError, match=AMBIGUOUS_SECTOR):
        sectors.classification_as_of(SYM, at("2024-07-01T00:00:00"))
    with pytest.raises(ArchiveError, match=AMBIGUOUS_SECTOR):
        sectors.feature_payloads([SYM], until=at("2024-07-01T00:00:00"))
    with pytest.raises(ArchiveError, match=AMBIGUOUS_SECTOR):
        build_feature_archive(store, [SYM], sectors_until=at("2024-07-01T00:00:00"))
    assert archive_status(store, [SYM], at("2024-07-01T00:00:00"))[SYM]["sector"] == AMBIGUOUS_SECTOR
    assert sectors.classification_as_of(SYM, at("2024-03-01T00:00:00")).sector_id == "BANKS"


def test_overlapping_agreeing_sources_are_not_ambiguous(root):
    ingest(root, ev(), ev(source="BSE_OFFICIAL", category=C.OFFICIAL_EXCHANGE_CLASSIFICATION_FILE,
                          published="2024-02-01T18:00:00+05:30"))
    assert archive(root).classification_as_of(SYM, at("2024-03-01T00:00:00")).sector_id == "BANKS"


def test_valid_until_is_honored(root):
    ingest(root, ev(valid_until="2024-07-01"))
    sectors = archive(root)
    assert sectors.classification_as_of(SYM, at("2024-06-30T23:59:59")).sector_id == "BANKS"
    with pytest.raises(ArchiveError, match=Reason.SECTOR_UNAVAILABLE):
        sectors.classification_as_of(SYM, at("2024-07-01T00:00:00"))
    with pytest.raises(SectorEvidenceError, match=R.INVALID_VALIDITY):
        decide(trusted(ev(valid_until="2023-12-31")), now=NOW)
    decision = decide(trusted(ev(valid_until="2024-07-01", doc={"valid_until": None})), now=NOW)
    assert not decision.verified and R.VALID_UNTIL_UNVERIFIED in decision.reasons


def test_successor_interval_is_correct_and_gapless(root):
    for published, boundary in (("2025-04-10T18:00:00+05:30", at("2025-04-10T18:00:00")),
                                ("2025-03-01T18:00:00+05:30", at("2025-04-01T00:00:00"))):
        sectors = reclassified(root / published[:10], fin_published=published)
        until = at("2025-12-31T00:00:00")
        banks, fin = sectors.feature_payloads([SYM], until=until)
        assert banks["sector_id"] == "BANKS" and fin["sector_id"] == "FINANCIAL_SERVICES"
        assert banks["valid_from"] == at("2024-01-01T00:00:00")
        assert banks["valid_until"] == fin["valid_from"] == boundary
        assert fin["valid_until"] == until + timedelta(microseconds=1)


def test_newer_record_does_not_erase_what_was_known_earlier(root):
    sectors = reclassified(root)
    early = sectors.feature_payloads([SYM], until=at("2025-03-01T00:00:00"))
    assert [p["sector_id"] for p in early] == ["BANKS"]
    features = build_feature_archive(ArchiveStore(root), [SYM], sectors_until=at("2025-12-31T00:00:00"))
    assert features.historical_sector(SYM, at("2025-04-05T00:00:00"))["sector_id"] == "BANKS"


# ---- 28-29 delisting / renames --------------------------------------------------------------------------------

def test_delisted_symbol_history_remains_archived(root):
    ingest(root, ev(symbol="GONECO", valid_from="2019-01-01", valid_until="2022-03-31",
                    published="2018-12-15T18:00:00+05:30"))
    assert "GONECO" not in ConfiguredSectorProvider()._mappings
    assert archive(root).classification_as_of("GONECO", at("2021-01-01T00:00:00")).sector_id == "BANKS"


def test_ticker_rename_is_not_guessed(root):
    ingest(root, ev(symbol="OLDNAME"))
    with pytest.raises(ArchiveError, match=Reason.SECTOR_UNAVAILABLE):
        archive(root).classification_as_of("NEWNAME", at("2024-06-01T00:00:00"))


# ---- 30-32 benchmark history ----------------------------------------------------------------------------------

def test_benchmark_stored_only_when_verified(root):
    receipt, code = ingest(root, ev(doc={"benchmark": None}))
    assert code == 0
    (record,) = archive(root).snapshots(SYM)
    assert record.is_verified and record.benchmark is None and R.BENCHMARK_UNVERIFIED in record.warnings
    assert record.provenance["claimed_benchmark"] == "NIFTY_BANK" and record.provenance["benchmark_verified"] is False
    unverified = decide(ev(), now=NOW).snapshot
    assert unverified.benchmark is None and not unverified.is_verified


def test_missing_benchmark_blocks_feature_payloads_and_sector_rs(root):
    ingest(root, ev(doc={"benchmark": None}, benchmark=None))
    store, T = ArchiveStore(root), at("2024-06-01T00:00:00")
    assert archive(root).classification_as_of(SYM, T).sector_id == "BANKS"
    assert archive(root).feature_payloads([SYM], until=T) == ()
    assert build_feature_archive(store, [SYM], sectors_until=T).historical_sector(SYM, T)["sector_id"] == "UNKNOWN"
    assert archive_status(store, [SYM], T)[SYM]["sector"] == "VERIFIED_SECTOR_BENCHMARK_UNVERIFIED"


def test_successor_without_benchmark_ends_predecessor_benchmark(root):
    sectors = reclassified(root, fin_benchmark=None)
    (banks,) = sectors.feature_payloads([SYM], until=at("2025-12-31T00:00:00"))
    assert banks["valid_until"] == at("2025-04-10T18:00:00")
    features = build_feature_archive(ArchiveStore(root), [SYM], sectors_until=at("2025-12-31T00:00:00"))
    assert features.historical_sector(SYM, at("2025-05-01T00:00:00"))["sector_id"] == "UNKNOWN"


def test_todays_benchmark_mapping_is_not_backdated(root):
    current = ConfiguredSectorProvider().classify("TCS", evaluation_time=NOW)
    assert current.benchmark == "^CNXIT"
    ingest(root, ev("IT", symbol="TCS", benchmark=None, doc={"benchmark": None}))
    ingest_current_classifications(root, [current], now=NOW)
    sectors = archive(root)
    assert sectors.classification_as_of("TCS", NOW + timedelta(days=1), scheme="NSE_INDEX_SECTOR").benchmark is None
    assert sectors.feature_payloads(["TCS"], until=NOW + timedelta(days=1), scheme="NSE_INDEX_SECTOR") == ()
    current_record = next(s for s in sectors.snapshots("TCS") if not s.is_verified)
    assert current_record.valid_from == NOW


# ---- 33-38 status, corruption, receipts -----------------------------------------------------------------------

def test_status_reports_earliest_latest_coverage_and_healthy_range(root):
    reclassified(root)
    report = sector_status(root, [SYM], scheme="NSE_INDEX_SECTOR", start=at("2024-01-01T00:00:00"),
                           end=at("2025-12-31T00:00:00"), now=NOW)
    (entry,) = report["entries"]
    assert report["status"] == entry["status"] == "HEALTHY" and entry["strict_sector_replay_safe"]
    assert entry["earliest_valid_from"] == at("2024-01-01T00:00:00").isoformat()
    assert entry["latest_valid_from"] == at("2025-04-01T00:00:00").isoformat()
    assert (entry["latest_sector"], entry["latest_benchmark"]) == ("FINANCIAL_SERVICES", "NIFTY_FIN_SERVICE")
    assert [i["sector_id"] for i in entry["replay_intervals"]] == ["BANKS", "FINANCIAL_SERVICES"]
    assert entry["verified_snapshots"] == 2 and entry["current_only_snapshots"] == 0


def test_status_reports_gaps(root):
    ingest(root, ev(valid_until="2024-06-01"), ev("FINANCIAL_SERVICES", valid_from="2024-09-01", version="v2",
                                                  benchmark="NIFTY_FIN_SERVICE"))
    (entry,) = sector_status(root, [SYM], start=at("2024-01-01T00:00:00"), end=at("2024-12-31T00:00:00"), now=NOW)["entries"]
    assert entry["status"] == "PARTIAL" and not entry["strict_sector_replay_safe"]
    assert entry["gaps"] == [{"from": at("2024-06-01T00:00:00").isoformat(), "until": at("2024-09-01T00:00:00").isoformat()}]
    early = sector_status(root, [SYM], start=at("2023-01-01T00:00:00"), end=at("2023-06-01T00:00:00"), now=NOW)
    assert early["status"] == "UNAVAILABLE"


def test_status_reports_overlaps_and_conflicts(root):
    ingest(root, ev())
    ingest(root, ev("FINANCIAL_SERVICES"))  # same identity, different sector -> CONFLICT receipt
    report = sector_status(root, [SYM], now=NOW)
    assert report["status"] == "CONFLICT" and report["entries"][0]["conflicts"] == {Reason.DUPLICATE_IDENTITY_CONFLICT: 1}
    other = root.parent / "overlap"
    ingest(other, ev())
    direct(other, snap("FINANCIAL_SERVICES", "2023-06-01T00:00:00", "2024-06-01T18:00:00", version="x1"))
    (entry,) = sector_status(other, [SYM], now=NOW)["entries"]
    assert entry["status"] == "AMBIGUOUS" and entry["overlaps"][0]["state"] == AMBIGUOUS_SECTOR
    assert entry["overlaps"][0]["from"] == at("2024-06-01T18:00:00").isoformat()


def test_status_reports_missing_benchmark(root):
    ingest(root, ev(doc={"benchmark": None}, benchmark=None))
    (entry,) = sector_status(root, [SYM], now=NOW)["entries"]
    assert entry["status"] == "PARTIAL" and entry["missing_benchmark_periods"]
    assert entry["missing_benchmark_periods"][0]["sector_id"] == "BANKS"


def test_status_no_history_and_current_only(root):
    assert sector_status(root, [SYM], now=NOW)["status"] == "NO_HISTORY"
    assert not root.exists()
    ingest_current_classifications(root, [ConfiguredSectorProvider().classify("TCS", evaluation_time=NOW)], now=NOW)
    (entry,) = sector_status(root, ["TCS"], now=NOW + timedelta(days=1))["entries"]
    assert entry["status"] == "UNAVAILABLE" and entry["current_only_snapshots"] == 1 and entry["verified_snapshots"] == 0


def test_corrupted_archive_reports_corrupt_and_fails_closed(tmp_path, root, capsys):
    ingest(root, ev())
    path = root / "records" / RecordType.SECTOR.value / f"{SYM}.jsonl"
    path.write_text(path.read_text().replace("BANKS", "METAL"))
    assert sector_status(root, [SYM], now=NOW)["status"] == "CORRUPT"
    with pytest.raises(ArchiveCorruptionError):
        ingest(root, ev(version="v9"))
    code = main(["--archive-root", str(root), "--source-file", str(write_csv(tmp_path)), *OFFICIAL_CLAIMS,
                 "--record-unverified"])
    assert code == EXIT_CORRUPT and "ARCHIVE_CORRUPTION_DETECTED" in capsys.readouterr().out


def test_receipt_checksum_works(root):
    ingest(root, ev())
    path = next((root / "sector_runs").glob("*.json"))
    assert load_receipt(path)["counts"] == {"ARCHIVED_VERIFIED": 1}
    path.write_text(path.read_text().replace("ARCHIVED_VERIFIED", "ARCHIVED_UNVERIFIED"))
    with pytest.raises(ArchiveCorruptionError):
        load_receipt(path)
    assert sector_status(root, [SYM], now=NOW)["status"] == "CORRUPT"


def test_batch_is_all_or_nothing(root):
    receipt, code = ingest(root, ev(), ev(symbol="XYZ", valid_until="2023-01-01"))
    assert code == EXIT_REJECTED
    assert sorted(r["outcome"] for r in receipt["results"]) == ["NOT_WRITTEN_BATCH_REJECTED", "REJECTED"]
    assert archive(root).snapshots(SYM) == []


def test_duplicate_rows_in_one_file_are_rejected(tmp_path, root):
    path = write_csv(tmp_path, "symbol,sector_id,valid_from\nABC,BANKS,2024-01-01\nABC,IT,2024-01-01\n")
    assert main(["--archive-root", str(root), "--source-file", str(path), *OFFICIAL_CLAIMS,
                 "--record-unverified"]) == EXIT_REJECTED
    assert not root.exists()


# ---- 39-40 CLI and replay -------------------------------------------------------------------------------------

def test_cli_has_no_trust_bypass():
    import argparse as _argparse
    seen = []
    original = _argparse._ActionsContainer.add_argument

    def spy(self, *names, **kwargs):
        seen.extend(names)
        return original(self, *names, **kwargs)
    _argparse._ActionsContainer.add_argument = spy
    try:
        parse_args(["--current-project-config"])
    finally:
        _argparse._ActionsContainer.add_argument = original
    assert set(seen) - {"-h", "--help"} == {
        "--archive-root", "--source-file", "--current-project-config", "--symbols", "--exchange", "--scheme",
        "--source", "--source-category", "--source-reference", "--source-document-id", "--version",
        "--published-at", "--publication-date", "--archive-captured-at", "--retrieved-at", "--record-unverified",
        "--dry-run"}
    for flag in ("--trusted", "--force-verified", "--official-confirmed", "--verifier"):
        with pytest.raises(SystemExit):
            parse_args(["--source-file", "x.csv", flag])


def test_historical_replay_gets_correct_sector_pit(root):
    reclassified(root, fin_published="2025-03-01T18:00:00+05:30")
    store = ArchiveStore(root)
    features = build_feature_archive(store, [SYM], sectors_until=at("2025-12-31T00:00:00"))
    before = features.historical_sector(SYM, at("2025-03-31T15:30:00"))
    after = features.historical_sector(SYM, at("2025-04-01T09:15:00"))
    assert (before["sector_id"], before["benchmark"]) == ("BANKS", "NIFTY_BANK")
    assert (after["sector_id"], after["benchmark"]) == ("FINANCIAL_SERVICES", "NIFTY_FIN_SERVICE")
    assert features.historical_sector(SYM, at("2023-12-15T17:00:00"))["sector_id"] == "UNKNOWN"
    assert archive_status(store, [SYM], at("2025-04-02T00:00:00"))[SYM]["sector"] == "VERIFIED_POINT_IN_TIME"


# ---- 41-48 unchanged policies ---------------------------------------------------------------------------------

def unchanged(*paths):
    names = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", BASELINE, *paths], cwd=ROOT).decode().split()
    assert names, paths
    for name in names:
        old = subprocess.check_output(["git", "show", f"{BASELINE}:{name}"], cwd=ROOT)
        assert (ROOT / name).read_bytes().replace(b"\r\n", b"\n") == old.replace(b"\r\n", b"\n"), name


def test_technical_v2_unchanged():
    unchanged("app/technical_v2")


def test_decision_unchanged():
    unchanged("app/analysis/decision_engine.py", "app/analysis/risk_engine.py")


def test_discovery_unchanged():
    unchanged("app/discovery")


def test_forecast_unchanged():
    unchanged("app/forecasting")


def test_valuation_unchanged():
    unchanged("app/valuation")


def test_membership_unchanged():
    unchanged("app/historical_data/membership.py", "app/historical_data/membership_ingest.py",
              "app/historical_data/membership_status.py", "app/historical_data/universe_archive.py")


def test_corporate_action_reconciliation_unchanged():
    unchanged("app/historical_data/corporate_actions.py", "app/historical_data/corporate_action_evidence.py",
              "app/historical_data/corporate_action_ingest.py", "app/historical_data/corporate_action_status.py")


def test_daily_capture_and_archive_core_unchanged():
    unchanged("app/historical_data/daily_bar_capture.py", "app/historical_data/capture_runner.py",
              "app/historical_data/capture_lock.py", "app/historical_data/capture_status.py",
              "app/historical_data/capture_schedule.py", "app/historical_data/store.py",
              "app/historical_data/models.py", "app/historical_data/validation.py",
              "app/historical_data/ingestion.py", "app/historical_data/market_archive.py", "app/data", "app/backtesting",
              "app/analysis/sector_rotation")
