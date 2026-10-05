"""Historical universe / membership capture: provider contract, PIT clocks, survivorship, revisions, CLI, status."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

from app.backtesting.archives import ArchiveError, universe_at
from app.backtesting.models import ReplayRequest, UniverseMode, utc
from app.data.universe.models import UniverseInstrument, UniverseSnapshot
from app.historical_data import ArchiveStore, RecordType, SurvivorshipStatus, VerificationStatus
from app.historical_data.capture_lock import ALREADY_RUNNING, ArchiveLock, CaptureLockError
from app.historical_data.membership import (AvailabilityBasis as A, AttestedEvidence, Completeness,
    CurrentUniverseMembershipProvider, EffectiveBasis as E, EvidenceKind as K, TrustedMembershipAttestation, MembershipError,
    MembershipEvidence, MembershipReason as M, SourceCategory as C, attest, current_snapshot_evidence, decide,
    normalize_symbols, register_trusted_verifier, universe_definition, unregister_trusted_verifier)
from app.historical_data.membership_ingest import (EXIT_CORRUPT, EXIT_NOT_REPLAYABLE, EXIT_REJECTED, EXIT_VERIFIED,
    build_evidence, parse_args, ingest_evidence, ingest_from_provider, load_receipt, load_receipts, main as ingest_main)
from app.historical_data.membership_status import membership_status, main as status_main
from app.historical_data.models import Reason
from app.historical_data.store import ArchiveCorruptionError
from app.historical_data.universe_archive import UniverseArchive

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "2298bd7"
NOW = datetime(2026, 10, 6, 6, 0, tzinfo=timezone.utc)
SHA = "ab" * 32
N50 = tuple(f"STK{i:02d}" for i in range(1, 51))
NIFTY = "NSE_NIFTY_50"


DOCS = {}


class TrustedFixtureMembershipVerifier:
    """Test-only trusted verifier: every fact comes from the document bytes, never from evidence claims."""
    name = "TEST_FIXTURE_VERIFIER"
    version = "fixture-1"

    def attest(self, evidence, document):
        data = json.loads(document)
        stamp = lambda key: None if data.get(key) is None else datetime.fromisoformat(data[key])
        return {"source_type": "TEST_FIXTURE_OFFICIAL_DOCUMENT", "universe_id": data["universe_id"],
                "source": data["source"], "version": data["version"], "symbols": data["symbols"],
                "delisted_symbols": data["delisted"], "membership_as_of": stamp("effective_at"),
                "available_at": stamp("available_at"), "complete": data["complete"], "basis": "TEST_FIXTURE_DOCUMENT"}


@pytest.fixture(autouse=True)
def trusted_fixture_verifier():
    register_trusted_verifier(TrustedFixtureMembershipVerifier())
    yield
    unregister_trusted_verifier(TrustedFixtureMembershipVerifier.name)


def document_for(evidence, **overrides):
    iso = lambda value: value.isoformat() if value else None
    data = {"universe_id": evidence.universe_id, "source": evidence.source, "version": evidence.version,
            "symbols": list(evidence.symbols), "delisted": list(evidence.delisted_symbols),
            "effective_at": iso(evidence.membership_as_of), "available_at": iso(evidence.available_at),
            "complete": evidence.completeness == Completeness.COMPLETE}
    data.update(overrides)
    return json.dumps(data, sort_keys=True).encode()


def trusted(evidence):
    document = DOCS.get(evidence.source_document_sha256)
    if document is None or evidence.evidence_kind != K.HISTORICAL_SOURCE:
        return evidence
    return attest(TrustedFixtureMembershipVerifier.name, evidence, document)


def members(*, drop=(), add=()):
    return tuple(sorted((set(N50) - set(drop)) | set(add)))


def ev(symbols=N50, *, uid=NIFTY, version="2024-03", effective=date(2024, 3, 28),
       published="2024-02-23T18:00:00+05:30", basis=A.OFFICIAL_PUBLICATION_TIMESTAMP,
       category=C.OFFICIAL_INDEX_CONSTITUENT_FILE, kind=K.HISTORICAL_SOURCE, completeness=Completeness.COMPLETE,
       declared="auto", retrieved=NOW - timedelta(hours=1), effective_basis=E.OFFICIAL_EFFECTIVE_DATE, **changes):
    if published is not None and basis != A.OFFICIAL_PUBLICATION_DATE and isinstance(published, str):
        published = datetime.fromisoformat(published)
    values = dict(source_reference="https://www.niftyindices.com/press-release/sample.pdf",
                  source_document_id="sample.pdf", source_document_sha256=SHA)
    values.update(changes)
    evidence = MembershipEvidence(uid, "NSE", "NSE_INDICES", category, kind, version, tuple(symbols), effective,
        effective_basis, published, basis, retrieved, completeness=completeness,
        declared_count=len(set(symbols)) if declared == "auto" else declared, **values)
    if "source_document_sha256" in changes:
        return evidence
    document = document_for(evidence)
    digest = hashlib.sha256(document).hexdigest()
    DOCS[digest] = document
    return replace(evidence, source_document_sha256=digest)


def at(text):
    return utc(datetime.fromisoformat(text))


def ingest(root, *items, trusted_path=True, **options):
    """Default: historical evidence goes through the trusted fixture verifier, as a real NSE adapter would."""
    options.setdefault("now", NOW)
    items = [trusted(i) if trusted_path and isinstance(i, MembershipEvidence) else i for i in items]
    return ingest_evidence(root, items, **options)


def outcomes(receipt):
    return [(r["outcome"], r["reason"]) for r in receipt["results"]]


def record_lines(root, uid=NIFTY):
    path = Path(root) / "records" / RecordType.UNIVERSE.value / f"{uid}.jsonl"
    return path.read_bytes() if path.exists() else b""


def replay(root, times, uid=NIFTY):
    times = tuple(at(t) for t in times)
    request = ReplayRequest("pit", (), times, universe_mode=UniverseMode.VERIFIED_POINT_IN_TIME_UNIVERSE,
                            membership=UniverseArchive(ArchiveStore(root)).membership_snapshots(uid, until=max(times)))
    return request


def symbols_at(root, when, uid=NIFTY):
    return universe_at(replay(root, (when,), uid), at(when))[0]


@pytest.fixture
def root(tmp_path):
    return tmp_path / "archive"


def current_universe(observed=NOW - timedelta(hours=2), symbols=("AAA", "BBB")):
    return UniverseSnapshot(tuple(UniverseInstrument(s, "NSE", s + "-EQ", "EQ", "EQ", "ANGEL", observed, observed)
                                  for s in symbols), "ANGEL_INSTRUMENT_MASTER", "master-2026-10-06", observed, observed)


REBALANCE_OLD = dict(version="2024-03", effective=date(2024, 3, 28), published="2024-02-23T18:00:00+05:30")
REBALANCE_NEW = dict(version="2024-09", effective=date(2024, 9, 30), published="2024-08-23T18:00:00+05:30")
NEW = members(drop=("STK07",), add=("NEWCO",))


def two_rebalances(root):
    receipt, code = ingest(root, ev(**REBALANCE_OLD), ev(NEW, **REBALANCE_NEW))
    assert code == EXIT_VERIFIED, receipt
    return receipt


# ---- 1, 21, 22: current universe ------------------------------------------------------------------------------

def test_current_universe_remains_current_only_unverified(root):
    receipt, code = ingest_from_provider(root, CurrentUniverseMembershipProvider(current_universe), "NSE_LISTED_EQUITY",
                                         now=NOW)
    assert code == EXIT_NOT_REPLAYABLE and outcomes(receipt) == [("ARCHIVED_CURRENT_ONLY", None)]
    [record] = UniverseArchive(ArchiveStore(root)).snapshots("NSE_LISTED_EQUITY")
    assert record.verification_status == VerificationStatus.CURRENT_ONLY_UNVERIFIED
    assert UniverseArchive(ArchiveStore(root)).membership_snapshots("NSE_LISTED_EQUITY", until=NOW) == ()


def test_current_instrument_master_not_backdated():
    evidence = current_snapshot_evidence("NSE_LISTED_EQUITY", current_universe())
    assert decide(evidence, now=NOW).snapshot.membership_as_of == evidence.retrieved_at
    backdated = replace(evidence, membership_as_of=datetime(2020, 1, 1, tzinfo=timezone.utc))
    with pytest.raises(MembershipError) as error:
        decide(backdated, now=NOW)
    assert error.value.reason == M.CURRENT_SNAPSHOT_BACKDATED
    with pytest.raises(MembershipError):
        decide(replace(evidence, available_at=datetime(2020, 1, 1, tzinfo=timezone.utc)), now=NOW)


def test_todays_angel_list_is_not_survivorship_free(root):
    ingest(root, current_snapshot_evidence("NSE_LISTED_EQUITY", current_universe()))
    [record] = UniverseArchive(ArchiveStore(root)).snapshots("NSE_LISTED_EQUITY")
    assert record.survivorship_status == SurvivorshipStatus.NOT_SURVIVORSHIP_FREE and not record.includes_delisted
    report = membership_status(root, now=NOW)
    assert report["status"] == "NO_HISTORY" and report["universes"][0]["survivorship_status"] == "UNAVAILABLE"


def test_current_snapshot_for_index_id_is_still_current_only():
    evidence = ev(category=C.CURRENT_PROVIDER_SNAPSHOT, kind=K.CURRENT_SNAPSHOT, effective=None, published=None,
                  basis=A.RETRIEVAL_TIME_ONLY, effective_basis=E.IN_EFFECT_AT_OBSERVATION)
    decision = decide(evidence, now=NOW)
    assert not decision.verified and decision.snapshot.verification_status == VerificationStatus.CURRENT_ONLY_UNVERIFIED


# ---- 2-7: verified snapshots and causal boundaries ------------------------------------------------------------

def test_historical_verified_snapshot_ingests(root):
    receipt, code = ingest(root, ev())
    assert code == EXIT_VERIFIED and outcomes(receipt) == [("ARCHIVED_VERIFIED", None)]
    [record] = UniverseArchive(ArchiveStore(root)).snapshots(NIFTY)
    assert record.is_verified and record.survivorship_status == SurvivorshipStatus.SURVIVORSHIP_FREE_VERIFIED
    assert record.includes_delisted and record.symbols == N50
    assert record.observed_at == record.available_at == at("2024-02-23T18:00:00+05:30")
    assert record.membership_as_of == at("2024-03-28T00:00:00+05:30")
    assert record.provenance["source_document_sha256"] in DOCS and record.provenance["verifier"] == TrustedFixtureMembershipVerifier.name
    # Our retrieval time is receipt evidence only; it never becomes availability.
    assert receipt["results"][0]["retrieved_at"] == (NOW - timedelta(hours=1)).isoformat()


def test_snapshot_unavailable_before_available_at(root):
    ingest(root, ev(published="2024-04-02T18:00:00+05:30"))
    archive = UniverseArchive(ArchiveStore(root))
    with pytest.raises(ArchiveError, match=Reason.MEMBERSHIP_REQUIRED):
        archive.snapshot_as_of(NIFTY, "2024-04-01T00:00:00+00:00")
    with pytest.raises(ArchiveError):
        symbols_at(root, "2024-04-02T12:29:59+00:00")
    assert symbols_at(root, "2024-04-02T12:30:00+00:00") == N50


def test_publication_date_only_available_from_end_of_ist_day(root):
    ingest(root, ev(published=date(2024, 3, 29), basis=A.OFFICIAL_PUBLICATION_DATE))
    [record] = UniverseArchive(ArchiveStore(root)).snapshots(NIFTY)
    assert record.available_at == at("2024-03-29T23:59:59.999999+05:30")
    with pytest.raises(ArchiveError):
        symbols_at(root, "2024-03-29T12:00:00+05:30")


def test_future_revision_invisible_earlier(root):
    two_rebalances(root)
    assert symbols_at(root, "2024-08-24T00:00:00+05:30") == N50
    assert symbols_at(root, "2024-09-29T23:59:59+05:30") == N50


def test_previous_membership_used_before_successor(root):
    two_rebalances(root)
    assert symbols_at(root, "2024-06-01T00:00:00+05:30") == N50
    assert symbols_at(root, "2024-10-01T00:00:00+05:30") == NEW


def test_added_symbol_appears_only_after_causal_boundary(root):
    two_rebalances(root)
    assert "NEWCO" not in symbols_at(root, "2024-09-29T23:59:59.999999+05:30")
    assert "NEWCO" in symbols_at(root, "2024-09-30T00:00:00+05:30")


def test_removed_symbol_disappears_only_after_causal_boundary(root):
    two_rebalances(root)
    assert "STK07" in symbols_at(root, "2024-09-29T23:59:59.999999+05:30")
    assert "STK07" not in symbols_at(root, "2024-09-30T00:00:00+05:30")


def test_receipt_reports_added_and_removed(root):
    receipt = two_rebalances(root)
    assert receipt["results"][1]["changes_vs_previous_verified"] == {
        "previous_version": "2024-03", "added": ["NEWCO"], "removed": ["STK07"]}


# ---- 8-11, 27: delisted, duplicates, conflicts, revisions ------------------------------------------------------

def test_delisted_historical_symbol_preserved(root):
    old = members(drop=("STK50",), add=("OLDCO",))
    receipt, code = ingest(root, ev(old, delisted_symbols=("OLDCO",)))
    assert code == EXIT_VERIFIED
    [record] = UniverseArchive(ArchiveStore(root)).snapshots(NIFTY)
    assert "OLDCO" in record.symbols and record.delisted_symbols == ("OLDCO",)
    assert "OLDCO" in symbols_at(root, "2024-05-01T00:00:00+05:30")
    with pytest.raises(MembershipError):
        ev(N50, delisted_symbols=("NOT_A_MEMBER",))


def test_exact_duplicate_is_idempotent(root):
    ingest(root, ev())
    before = record_lines(root)
    receipt, code = ingest(root, ev(retrieved=NOW - timedelta(minutes=5)))
    assert code == EXIT_VERIFIED and outcomes(receipt) == [("DUPLICATE_VERIFIED", None)]
    assert record_lines(root) == before and len(UniverseArchive(ArchiveStore(root)).snapshots(NIFTY)) == 1


def test_same_identity_different_symbols_conflicts(root):
    ingest(root, ev())
    before = record_lines(root)
    receipt, code = ingest(root, ev(members(drop=("STK01",), add=("XYZ",))))
    assert code == EXIT_REJECTED and outcomes(receipt) == [("CONFLICT", Reason.DUPLICATE_IDENTITY_CONFLICT)]
    assert record_lines(root) == before


def test_later_explicit_revision_preserved(root):
    ingest(root, ev())
    revised = members(drop=("STK02",), add=("FIXCO",))
    receipt, code = ingest(root, ev(revised, version="2024-03-r1", revision_of="2024-03",
                                    published="2024-03-27T18:00:00+05:30"))
    assert code == EXIT_VERIFIED, receipt
    assert len(UniverseArchive(ArchiveStore(root)).snapshots(NIFTY)) == 2
    assert symbols_at(root, "2024-03-28T10:00:00+05:30") == revised


def test_same_day_revision_order_enforced(root):
    ingest(root, ev())
    early = ev(members(add=("X1",), drop=("STK03",)), version="r-early", revision_of="2024-03",
               published="2024-02-22T18:00:00+05:30")
    missing = ev(members(add=("X2",), drop=("STK03",)), version="r-missing", revision_of="nope",
                 published="2024-03-01T18:00:00+05:30")
    receipt, code = ingest(root, early, missing)
    assert code == EXIT_REJECTED
    assert outcomes(receipt) == [("CONFLICT", M.REVISION_ORDER_INVALID), ("CONFLICT", M.REVISION_TARGET_MISSING)]


def test_conflicting_equal_effective_date_snapshots_fail_closed(root):
    ingest(root, ev())
    rival = ev(members(drop=("STK04",), add=("RIVAL",)), version="2024-03-other", published="2024-02-24T18:00:00+05:30")
    receipt, code = ingest(root, rival)
    assert code == EXIT_REJECTED and outcomes(receipt) == [("CONFLICT", M.CONFLICTING_SOURCE_REVISION)]
    same_clock = ev(members(drop=("STK05",), add=("RIVAL2",)), version="2024-03-same")
    assert outcomes(ingest(root, same_clock)[0]) == [("CONFLICT", M.CONFLICTING_SOURCE_REVISION)]
    assert len(UniverseArchive(ArchiveStore(root)).snapshots(NIFTY)) == 1


# ---- 12-15: fail-closed evidence ------------------------------------------------------------------------------

def test_ambiguous_publication_availability_fails_closed(root):
    evidence = ev(published=None, basis=A.UNKNOWN)
    receipt, code = ingest(root, evidence)
    assert code == EXIT_REJECTED and outcomes(receipt) == [("REJECTED", M.PUBLICATION_AVAILABILITY_UNVERIFIED)]
    assert record_lines(root) == b""
    receipt, code = ingest(root, evidence, allow_unverified=True)
    assert code == EXIT_NOT_REPLAYABLE and outcomes(receipt) == [("ARCHIVED_UNVERIFIED", None)]
    [record] = UniverseArchive(ArchiveStore(root)).snapshots(NIFTY)
    assert record.verification_status == VerificationStatus.UNVERIFIED and record.available_at is None
    assert record.survivorship_status == SurvivorshipStatus.NOT_SURVIVORSHIP_FREE
    with pytest.raises(ArchiveError):
        symbols_at(root, "2025-01-01T00:00:00+05:30")


def test_archive_capture_timestamp_is_not_publication_proof():
    decision = decide(ev(basis=A.ARCHIVE_CAPTURE_TIMESTAMP, category=C.ARCHIVED_OFFICIAL_FILE_CAPTURE,
                         effective_basis=E.IN_EFFECT_AT_OBSERVATION), now=NOW)
    assert not decision.verified and set(decision.reasons) == {
        M.SOURCE_NOT_OFFICIAL_HISTORICAL, M.EFFECTIVE_DATE_UNVERIFIED, M.PUBLICATION_AVAILABILITY_UNVERIFIED,
        M.TRUSTED_VERIFIER_ATTESTATION_REQUIRED}


def test_publication_after_retrieval_not_verified():
    decision = decide(ev(published="2024-02-23T18:00:00+05:30", retrieved=datetime(2024, 2, 1, tzinfo=timezone.utc)),
                      now=NOW)
    assert not decision.verified and M.PUBLISHED_AFTER_RETRIEVAL in decision.reasons


def test_missing_effective_date_rejected(root):
    receipt, code = ingest(root, ev(effective=None))
    assert code == EXIT_REJECTED and outcomes(receipt) == [("REJECTED", M.MISSING_EFFECTIVE_DATE)]


@pytest.mark.parametrize("changes", [dict(source_reference=None), dict(source_document_sha256=None),
                                     dict(source_document_sha256="not-a-hash")])
def test_invalid_source_provenance_rejected(root, changes):
    receipt, code = ingest(root, ev(**changes))
    assert code == EXIT_REJECTED and outcomes(receipt) == [("REJECTED", M.INVALID_SOURCE_PROVENANCE)]


def test_empty_source_name_rejected():
    with pytest.raises(MembershipError) as error:
        replace(ev(), source=" ")
    assert error.value.reason == M.INVALID_SOURCE_PROVENANCE


def test_incomplete_claimed_universe_rejected(root):
    short = N50[:-1]
    assert outcomes(ingest(root, ev(short))[0]) == [("REJECTED", M.INCOMPLETE_CLAIMED_UNIVERSE)]
    assert outcomes(ingest(root, ev(declared=51))[0]) == [("REJECTED", M.INCOMPLETE_CLAIMED_UNIVERSE)]
    assert outcomes(ingest(root, ev(completeness=Completeness.PARTIAL))[0]) == [("REJECTED", M.INCOMPLETE_CLAIMED_UNIVERSE)]
    assert record_lines(root) == b""
    odd = N50 + ("DVR",)
    assert ingest(root, ev(odd, nominal_size_exception="Index notice lists 51 securities incl. DVR"))[1] == EXIT_VERIFIED


# ---- 16-20: identities and normalization ---------------------------------------------------------------------

def test_different_universe_ids_never_mixed(root):
    n100 = tuple(f"BIG{i:03d}" for i in range(1, 101))
    ingest(root, ev(), ev(n100, uid="NSE_NIFTY_100", version="n100-2024-03"))
    store = ArchiveStore(root)
    assert store.keys(RecordType.UNIVERSE) == ["NSE_NIFTY_100", NIFTY]
    assert {s.universe_id for s in UniverseArchive(store).snapshots(NIFTY)} == {NIFTY}
    assert symbols_at(root, "2024-05-01T00:00:00+05:30", "NSE_NIFTY_100") == n100


def test_nifty50_snapshot_cannot_satisfy_nifty500_request(root):
    ingest(root, ev())
    assert UniverseArchive(ArchiveStore(root)).membership_snapshots("NSE_NIFTY_500", until=NOW) == ()
    with pytest.raises(ArchiveError, match="VERIFIED_MEMBERSHIP_SNAPSHOT_REQUIRED"):
        symbols_at(root, "2024-05-01T00:00:00+05:30", "NSE_NIFTY_500")
    assert outcomes(ingest(root, ev(uid="NSE_NIFTY_500", version="x"))[0]) == [
        ("REJECTED", M.INCOMPLETE_CLAIMED_UNIVERSE)]


def test_custom_universe_cannot_masquerade_as_index(root):
    custom = dict(category=C.CUSTOM_DEFINITION, kind=K.CUSTOM_DEFINITION, effective_basis=E.UNKNOWN)
    assert outcomes(ingest(root, ev(**custom))[0]) == [("REJECTED", M.UNIVERSE_IDENTITY_MISMATCH)]
    assert outcomes(ingest(root, ev(uid="CUSTOM_MOMENTUM"))[0]) == [("REJECTED", M.UNIVERSE_IDENTITY_MISMATCH)]
    assert outcomes(ingest(root, ev(uid="NIFTY50"))[0]) == [("REJECTED", M.UNKNOWN_UNIVERSE_ID)]
    assert outcomes(ingest(root, ev(category=C.OFFICIAL_EXCHANGE_SECURITIES_FILE))[0]) == [
        ("REJECTED", M.UNIVERSE_IDENTITY_MISMATCH)]
    receipt, code = ingest(root, ev(("AAA", "BBB"), uid="CUSTOM_MOMENTUM", completeness=Completeness.UNKNOWN,
                                    declared=None, **custom))
    assert code == EXIT_NOT_REPLAYABLE and outcomes(receipt) == [("ARCHIVED_UNVERIFIED", None)]
    assert UniverseArchive(ArchiveStore(root)).membership_snapshots("CUSTOM_MOMENTUM", until=NOW) == ()
    assert universe_definition("NSE_LISTED_EQUITY").kind.value == "EXCHANGE_LISTED_EQUITY"


def test_symbol_normalization_deterministic():
    a = decide(ev(tuple(f" stk{i:02d} " for i in range(50, 0, -1))), now=NOW).snapshot
    b = decide(ev(N50), now=NOW).snapshot
    assert a.symbols == b.symbols == N50 and a.content_hash == b.content_hash
    with pytest.raises(MembershipError) as error:
        normalize_symbols(["TCS", "tcs"])
    assert error.value.reason == M.AMBIGUOUS_DUPLICATE_SYMBOLS
    with pytest.raises(MembershipError):
        normalize_symbols(["^NSEI"])


def test_ticker_rename_not_guessed(root):
    old = members(drop=("STK10",), add=("MCDOWELL-N",))
    new = members(drop=("STK10",), add=("UNITDSPR",))
    ingest(root, ev(old, **REBALANCE_OLD), ev(new, **REBALANCE_NEW))
    assert "MCDOWELL-N" in symbols_at(root, "2024-06-01T00:00:00+05:30")
    assert "UNITDSPR" not in symbols_at(root, "2024-06-01T00:00:00+05:30")
    assert "MCDOWELL-N" not in symbols_at(root, "2024-10-01T00:00:00+05:30")


# ---- 23-26: replay integration --------------------------------------------------------------------------------

def test_replay_before_and_after_rebalance(root):
    two_rebalances(root)
    request = replay(root, ("2024-06-03T10:00:00+05:30", "2024-10-03T10:00:00+05:30"))
    before, meta_before = universe_at(request, request.evaluation_times[0])
    after, meta_after = universe_at(request, request.evaluation_times[1])
    assert before == N50 and after == NEW
    assert meta_before["version"].startswith("2024-03:") and meta_after["version"].startswith("2024-09:")
    assert meta_after["survivorship_status"] == "VERIFIED_MEMBERSHIP_INCLUDING_DELISTED"


def test_replay_cannot_see_revision_published_later(root):
    ingest(root, ev())
    revised = members(drop=("STK02",), add=("FIXCO",))
    ingest(root, ev(revised, version="2024-03-r1", revision_of="2024-03", published="2024-04-15T18:00:00+05:30"))
    request = replay(root, ("2024-04-01T10:00:00+05:30", "2024-04-16T10:00:00+05:30"))
    assert universe_at(request, request.evaluation_times[0])[0] == N50
    assert universe_at(request, request.evaluation_times[1])[0] == revised


def test_membership_gaps_fail_strict_replay(root):
    ingest(root, ev(valid_until=at("2024-06-30T00:00:00+05:30")), ev(NEW, **REBALANCE_NEW))
    request = replay(root, ("2024-05-01T10:00:00+05:30", "2024-07-15T10:00:00+05:30", "2024-10-01T10:00:00+05:30"))
    assert universe_at(request, request.evaluation_times[0])[0] == N50
    with pytest.raises(ArchiveError, match="VERIFIED_MEMBERSHIP_SNAPSHOT_REQUIRED"):
        universe_at(request, request.evaluation_times[1])
    assert universe_at(request, request.evaluation_times[2])[0] == NEW
    with pytest.raises(ArchiveError):
        symbols_at(root, "2024-01-01T00:00:00+05:30")


# ---- 28-29: status --------------------------------------------------------------------------------------------

def test_status_reports_earliest_latest_coverage(root):
    two_rebalances(root)
    [u] = membership_status(root, now=NOW)["universes"]
    assert u["verified_snapshots"] == 2
    assert u["earliest_effective"] == at("2024-03-28T00:00:00+05:30").isoformat()
    assert u["latest_effective"] == at("2024-09-30T00:00:00+05:30").isoformat()
    assert u["replay_coverage"] == {"from": at("2024-03-28T00:00:00+05:30").isoformat(), "until": None, "open_ended": True}
    assert u["includes_delisted"] == "ALL" and u["survivorship_status"] == "SURVIVORSHIP_FREE_VERIFIED_WITHIN_COVERAGE"
    assert u["coverage_gaps"] == [{"from": None, "until": u["replay_coverage"]["from"]}]
    assert u["warnings"][0]["code"] == "LATEST_SNAPSHOT_CARRIED_FORWARD_UNTIL_SUCCESSOR"
    assert membership_status(root, now=NOW)["status"] == "COVERED"


def test_status_does_not_overclaim_survivorship(root, tmp_path):
    ingest(root, ev(valid_until=at("2024-06-30T00:00:00+05:30")), ev(NEW, **REBALANCE_NEW))
    report = membership_status(root, now=NOW)
    [u] = report["universes"]
    assert report["status"] == "PARTIAL" and u["survivorship_status"] == "PARTIAL_SURVIVORSHIP_COVERAGE"
    assert u["coverage_gaps"][1] == {"from": at("2024-06-30T00:00:00+05:30").isoformat(),
                                     "until": at("2024-09-30T00:00:00+05:30").isoformat()}
    other = tmp_path / "other"
    ingest(other, ev(published=None, basis=A.UNKNOWN), allow_unverified=True)
    [u] = membership_status(other, now=NOW)["universes"]
    assert u["survivorship_status"] == "UNAVAILABLE" and u["replay_coverage"] is None
    assert membership_status(other, [NIFTY, "NSE_NIFTY_500"], now=NOW)["status"] == "NO_HISTORY"


def test_status_is_read_only(tmp_path, capsys):
    missing = tmp_path / "missing"
    assert status_main(["--archive-root", str(missing), "--universe-id", NIFTY]) == 1
    assert not missing.exists() and json.loads(capsys.readouterr().out)["status"] == "NO_HISTORY"


def test_status_counts_rejections(root):
    ingest(root, ev())
    ingest(root, ev(members(drop=("STK01",), add=("XYZ",))))
    [u] = membership_status(root, now=NOW)["universes"]
    assert u["ingest_outcomes"] == {"ARCHIVED_VERIFIED": 1, "CONFLICT": 1}
    assert u["quarantined"] == {Reason.DUPLICATE_IDENTITY_CONFLICT: 1}


# ---- 30-32: CLI, receipts, corruption --------------------------------------------------------------------------

def write_csv(path, symbols, extra_header=""):
    lines = ["Company Name,Industry,Symbol,Series,ISIN Code" + extra_header]
    lines += [f"{s} Ltd.,Industry,{s},EQ,INE000000000" for s in symbols]
    path.write_text("\ufeff" + "\r\n".join(lines) + "\r\n", encoding="utf-8")
    return path


CLI = ["--universe-id", NIFTY, "--source", "NSE_INDICES", "--source-category", "OFFICIAL_INDEX_CONSTITUENT_FILE",
       "--source-reference", "https://www.niftyindices.com/sample.pdf", "--version", "2024-03",
       "--effective-date", "2024-03-28", "--published-at", "2024-02-23T18:00:00+05:30", "--declared-count", "50",
       "--complete"]


def test_fabricated_csv_with_all_official_flags_cannot_verify(root, tmp_path, capsys):
    source = write_csv(tmp_path / "ind_nifty50list.csv", N50)
    assert ingest_main(["--archive-root", str(root), "--source-file", str(source), *CLI]) == EXIT_REJECTED
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["counts"] == {"REJECTED": 1}
    assert receipt["results"][0]["reasons"] == [M.TRUSTED_VERIFIER_ATTESTATION_REQUIRED]
    assert record_lines(root) == b""
    assert ingest_main(["--archive-root", str(root), "--source-file", str(source), *CLI, "--dry-run"]) == EXIT_NOT_REPLAYABLE
    assert json.loads(capsys.readouterr().out)["verified"] is False


def test_record_unverified_preserves_fabricated_claims_as_unverified(root, tmp_path, capsys):
    source = write_csv(tmp_path / "ind_nifty50list.csv", N50)
    args = ["--archive-root", str(root), "--source-file", str(source), *CLI, "--record-unverified"]
    assert ingest_main(args) == EXIT_NOT_REPLAYABLE
    assert json.loads(capsys.readouterr().out)["counts"] == {"ARCHIVED_UNVERIFIED": 1}
    [record] = UniverseArchive(ArchiveStore(root)).snapshots(NIFTY)
    assert record.verification_status == VerificationStatus.UNVERIFIED and record.available_at is None
    assert record.survivorship_status == SurvivorshipStatus.NOT_SURVIVORSHIP_FREE
    assert record.provenance["source_document_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert record.provenance["unverified_reasons"] == [M.TRUSTED_VERIFIER_ATTESTATION_REQUIRED]
    assert UniverseArchive(ArchiveStore(root)).membership_snapshots(NIFTY, until=NOW) == ()
    assert ingest_main(args) == EXIT_NOT_REPLAYABLE
    assert json.loads(capsys.readouterr().out)["counts"] == {"DUPLICATE_UNVERIFIED": 1}


@pytest.mark.parametrize("override", [
    ["--source-reference", "https://www.nseindia.com/content/indices/ind_nifty50list.csv"],
    ["--source-reference", "https://archives.nseindia.com/content/indices/ind_nifty50list.csv"],
    ["--source-reference", "https://www.niftyindices.com/Press_Release/ind_prs23082024.pdf"],
    ["--source", "NSE"], ["--source", "TEST_FIXTURE_VERIFIER"],
    ["--source-document-id", "ind_prs23082024.pdf"],
    ["--version", "2024-09", "--effective-date", "2024-09-30"],
])
@pytest.mark.parametrize("clock", [["--published-at", "2024-02-23T18:00:00+05:30"],
                                   ["--publication-date", "2024-02-23"]])
def test_reference_domain_and_date_strings_cannot_bypass_verifier(root, tmp_path, capsys, override, clock):
    source = write_csv(tmp_path / "n.csv", N50)
    base = [a for a in CLI if a not in ("--published-at", "2024-02-23T18:00:00+05:30")]
    args = base + clock
    for flag, value in zip(override[::2], override[1::2]):
        i = args.index(flag) if flag in args else None
        if i is None:
            args += [flag, value]
        else:
            args[i + 1] = value
    assert ingest_main(["--archive-root", str(root), "--source-file", str(source), *args]) == EXIT_REJECTED
    assert json.loads(capsys.readouterr().out)["results"][0]["reasons"][-1] == M.TRUSTED_VERIFIER_ATTESTATION_REQUIRED
    assert record_lines(root) == b""


def test_json_metadata_cannot_carry_verifier_or_attestation(root, tmp_path, capsys):
    for key in ("verifier", "attestation", "verification_status"):
        source = tmp_path / f"{key}.json"
        source.write_text(json.dumps({"schema": "historical-membership-source-v1", key: "TEST_FIXTURE_VERIFIER",
                                      "symbols": list(N50)}), encoding="utf-8")
        assert ingest_main(["--archive-root", str(root), "--source-file", str(source), *CLI]) == EXIT_REJECTED
        assert json.loads(capsys.readouterr().out)["reason"] == M.MALFORMED_SOURCE
    assert not root.exists()


def test_only_trusted_verifier_attestation_produces_verified(root):
    evidence = ev()
    assert outcomes(ingest(root, evidence, trusted_path=False)[0]) == [
        ("REJECTED", M.TRUSTED_VERIFIER_ATTESTATION_REQUIRED)]
    assert record_lines(root) == b""
    attested = trusted(evidence)
    assert isinstance(attested, AttestedEvidence) and attested.attestation.verifier == TrustedFixtureMembershipVerifier.name
    receipt, code = ingest(root, attested, trusted_path=False)
    assert code == EXIT_VERIFIED and outcomes(receipt) == [("ARCHIVED_VERIFIED", None)]
    [record] = UniverseArchive(ArchiveStore(root)).snapshots(NIFTY)
    assert record.provenance["verifier"] == TrustedFixtureMembershipVerifier.name


def test_forged_or_unregistered_attestation_rejected(root):
    evidence = ev()
    forged = TrustedMembershipAttestation(TrustedFixtureMembershipVerifier.name, "fixture-1", "FORGED", NIFTY,
        evidence.source, evidence.version, evidence.source_document_sha256, evidence.symbols, (),
        evidence.membership_as_of, evidence.available_at, True, "FORGED")
    decision = decide(evidence, now=NOW, attestation=forged)
    assert not decision.verified and decision.reasons == (M.UNTRUSTED_ATTESTATION,)
    with pytest.raises(MembershipError) as error:
        attest("NSE_INDICES_OFFICIAL", evidence, DOCS[evidence.source_document_sha256])
    assert error.value.reason == M.UNTRUSTED_VERIFIER
    attested = trusted(evidence)
    unregister_trusted_verifier(TrustedFixtureMembershipVerifier.name)
    assert decide(attested, now=NOW).reasons == (M.UNTRUSTED_ATTESTATION,)


def test_verifier_facts_must_match_every_claim():
    genuine = ev()
    document = DOCS[genuine.source_document_sha256]
    for claim in (replace(genuine, symbols=NEW), replace(genuine, available_at=at("2024-02-01T00:00:00+05:30")),
                  replace(genuine, membership_as_of=at("2024-01-01T00:00:00+05:30")),
                  replace(genuine, version="other"), replace(genuine, completeness=Completeness.COMPLETE,
                                                             delisted_symbols=("STK01",))):
        decision = decide(attest(TrustedFixtureMembershipVerifier.name, claim, document), now=NOW)
        assert not decision.verified and M.ATTESTATION_MISMATCH in decision.reasons
    other = replace(genuine, source_document_sha256="cd" * 32)
    assert M.ATTESTATION_MISMATCH in decide(attest(TrustedFixtureMembershipVerifier.name, other, document), now=NOW).reasons


def attested_variant(evidence, **document_overrides):
    document = document_for(evidence, **document_overrides)
    claim = replace(evidence, source_document_sha256=hashlib.sha256(document).hexdigest())
    return attest(TrustedFixtureMembershipVerifier.name, claim, document)


@pytest.mark.parametrize("override,reason", [
    (dict(available_at=None), M.PUBLICATION_AVAILABILITY_UNVERIFIED),
    (dict(effective_at=None), M.EFFECTIVE_DATE_UNVERIFIED),
    (dict(complete=False), M.INCOMPLETE_CLAIMED_UNIVERSE),
])
def test_trusted_verifier_without_proof_does_not_verify(root, override, reason):
    item = attested_variant(ev(), **override)
    decision = decide(item, now=NOW)
    assert not decision.verified and decision.reasons == (reason,)
    receipt, code = ingest(root, item, trusted_path=False)
    assert code == EXIT_REJECTED and outcomes(receipt) == [("REJECTED", reason)] and record_lines(root) == b""


def test_trusted_attestation_hash_or_source_mismatch_rejected(root):
    genuine = ev()
    document = DOCS[genuine.source_document_sha256]
    for claim in (replace(genuine, source_document_sha256="cd" * 32), replace(genuine, source="SOMEONE_ELSE")):
        receipt, code = ingest(root, attest(TrustedFixtureMembershipVerifier.name, claim, document), trusted_path=False)
        assert code == EXIT_REJECTED and outcomes(receipt) == [("REJECTED", M.ATTESTATION_MISMATCH)]
    assert record_lines(root) == b""


BASE = ["--universe-id", NIFTY, "--source", "LOCAL_FILE", "--version", "fake-1", "--source-category",
        "USER_SUPPLIED_UNOFFICIAL", "--source-reference", "local"]


@pytest.mark.parametrize("claims", [
    ["--source-category", "OFFICIAL_INDEX_CONSTITUENT_FILE", "--effective-date", "2024-03-28"],
    ["--source-reference", "https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv",
     "--effective-date", "2024-03-28"],
    ["--effective-date", "2024-03-28"],
    ["--effective-date", "2024-03-28", "--publication-date", "2024-02-23"],
    ["--effective-date", "2024-03-28", "--complete", "--declared-count", "50"],
    ["--source-category", "OFFICIAL_INDEX_CONSTITUENT_FILE", "--source", "NSE_INDICES",
     "--source-reference", "https://www.nseindia.com/notice.pdf", "--effective-at", "2024-03-28T00:00:00+05:30",
     "--published-at", "2024-02-23T18:00:00+05:30", "--complete", "--declared-count", "50"],
    ["--source-category", "OFFICIAL_INDEX_CONSTITUENT_FILE"],
])
def test_fabricated_csv_claims_never_verify(root, tmp_path, capsys, claims):
    source = write_csv(tmp_path / "fake.csv", N50)
    args = list(BASE)
    pairs, i = [], 0
    while i < len(claims):
        if claims[i] == "--complete":
            args.append("--complete")
            i += 1
            continue
        pairs.append((claims[i], claims[i + 1]))
        i += 2
    for flag, value in pairs:
        if flag in args:
            args[args.index(flag) + 1] = value
        else:
            args += [flag, value]
    for extra in ([], ["--record-unverified"]):
        code = ingest_main(["--archive-root", str(root), "--source-file", str(source), *args, *extra])
        assert code in (EXIT_REJECTED, EXIT_NOT_REPLAYABLE) and "_VERIFIED\"" not in capsys.readouterr().out
    assert not [s for s in UniverseArchive(ArchiveStore(root)).snapshots(NIFTY) if s.is_verified]
    with pytest.raises(ArchiveError):
        symbols_at(root, "2024-05-01T00:00:00+05:30")


def test_generic_cli_has_no_trust_bypass_option(capsys):
    with pytest.raises(SystemExit):
        parse_args(["--help"])
    text = capsys.readouterr().out.lower()
    for word in ("--trust", "--force", "--verified", "--official-confirmed", "--attest", "--verifier"):
        assert word not in text
    for flag in ("--trusted", "--force-verified", "--verified", "--official-confirmed", "--verifier"):
        with pytest.raises(SystemExit) as raised:
            parse_args(["--source-file", "x.csv", flag])
        assert raised.value.code == 2


def test_no_trusted_verifier_registered_in_production():
    out = subprocess.check_output([sys.executable, "-c", "from app.historical_data.membership import TRUSTED_VERIFIERS;"
                                   "print(len(TRUSTED_VERIFIERS))"], cwd=ROOT, text=True)
    assert out.strip() == "0"


def test_stored_observed_at_is_public_observation_not_retrieval(root):
    receipt, _ = ingest(root, ev())
    [record] = UniverseArchive(ArchiveStore(root)).snapshots(NIFTY)
    retrieved = NOW - timedelta(hours=1)
    assert record.observed_at == record.available_at != retrieved
    assert record.provenance["observed_at_semantics"] == "PUBLIC_OBSERVATION_AT_ATTESTED_PUBLICATION_NOT_RETRIEVAL_TIME"
    assert receipt["results"][0]["retrieved_at"] == retrieved.isoformat()


def test_cli_json_source_and_dry_run(root, tmp_path, capsys):
    source = tmp_path / "n50.json"
    source.write_text(json.dumps({"schema": "historical-membership-source-v1", "universe_id": NIFTY,
        "source": "NSE_INDICES", "source_category": "OFFICIAL_INDEX_CONSTITUENT_FILE", "version": "2024-03",
        "source_reference": "https://x/notice.pdf", "effective_date": "2024-03-28", "publication_date": "2024-02-23",
        "declared_count": 50, "completeness": "COMPLETE", "symbols": list(N50)}), encoding="utf-8")
    assert ingest_main(["--archive-root", str(root), "--source-file", str(source), "--dry-run"]) == EXIT_NOT_REPLAYABLE
    out = json.loads(capsys.readouterr().out)
    assert out["verified"] is False and out["reasons"] == [M.TRUSTED_VERIFIER_ATTESTATION_REQUIRED]
    assert not root.exists()
    assert ingest_main(["--archive-root", str(root), "--source-file", str(source), "--version", "other"]) == EXIT_REJECTED
    assert "differs" in json.loads(capsys.readouterr().out)["detail"] and not root.exists()


@pytest.mark.parametrize("content,name", [
    ("Company,Ticker\nA,AAA\n", "bad.csv"),
    ("Symbol\n", "empty.csv"),
    ("Symbol,Series\nAAA\n", "ragged.csv"),
    ('{"schema": "wrong", "symbols": ["AAA"]}', "bad.json"),
    ('{"schema": "historical-membership-source-v1", "symbols": ["AAA"], "surprise": 1}', "unknown.json"),
    ("not json", "broken.json"),
    ("Symbol\nAAA\n", "list.txt"),
])
def test_malformed_source_file_rejected(root, tmp_path, capsys, content, name):
    source = tmp_path / name
    source.write_text(content, encoding="utf-8")
    assert ingest_main(["--archive-root", str(root), "--source-file", str(source), *CLI]) == EXIT_REJECTED
    out = json.loads(capsys.readouterr().out)
    assert out["reason"] == M.MALFORMED_SOURCE and out["archive_written"] is False and not root.exists()


def test_naive_timestamp_rejected(tmp_path):
    source = write_csv(tmp_path / "n.csv", N50)
    cli = {"universe_id": NIFTY, "source": "S", "version": "v", "source_category": "OFFICIAL_INDEX_CONSTITUENT_FILE",
           "published_at": "2024-02-23T18:00:00"}
    with pytest.raises(MembershipError) as error:
        build_evidence(source, cli, retrieved_at=NOW)
    assert error.value.reason == M.MALFORMED_SOURCE


def test_ingest_receipt_checksum_and_integrity(root):
    receipt, _ = ingest(root, ev())
    path = Path(root) / receipt["receipt_path"]
    assert load_receipt(path)["counts"] == {"ARCHIVED_VERIFIED": 1} and len(load_receipts(root)) == 1
    path.write_text(path.read_text(encoding="utf-8").replace("ARCHIVED_VERIFIED", "ARCHIVED_VERIFIEX"), encoding="utf-8")
    with pytest.raises(ArchiveCorruptionError):
        load_receipt(path)
    assert membership_status(root, now=NOW)["status"] == "CORRUPT"


def test_archive_corruption_still_detected(root, tmp_path, capsys):
    ingest(root, ev())
    path = Path(root) / "records" / RecordType.UNIVERSE.value / f"{NIFTY}.jsonl"
    path.write_bytes(path.read_bytes().replace(b"STK01", b"STK99", 1))
    with pytest.raises(ArchiveCorruptionError):
        ingest(root, ev(NEW, **REBALANCE_NEW))
    assert membership_status(root, now=NOW)["status"] == "CORRUPT"
    source = write_csv(tmp_path / "n.csv", N50)
    assert ingest_main(["--archive-root", str(root), "--source-file", str(source), *CLI]) == EXIT_CORRUPT
    assert json.loads(capsys.readouterr().out)["outcome"] == "ARCHIVE_CORRUPTION_DETECTED"


def test_concurrent_ingest_blocked_by_archive_lock(root, tmp_path, capsys):
    source = write_csv(tmp_path / "n.csv", N50)
    with ArchiveLock(root, "test-holder"):
        with pytest.raises(CaptureLockError) as error:
            ingest(root, ev())
        assert error.value.reason == ALREADY_RUNNING
        assert ingest_main(["--archive-root", str(root), "--source-file", str(source), *CLI]) == EXIT_REJECTED
        assert json.loads(capsys.readouterr().out)["outcome"] == ALREADY_RUNNING
    assert record_lines(root) == b""


def test_cli_module_entrypoint(root, tmp_path):
    source = write_csv(tmp_path / "n.csv", N50)
    done = subprocess.run([sys.executable, "-m", "app.historical_data.membership_ingest", "--archive-root", str(root),
                           "--source-file", str(source), *CLI, "--record-unverified"], cwd=ROOT, capture_output=True,
                          text=True)
    assert done.returncode == EXIT_NOT_REPLAYABLE, done.stderr
    done = subprocess.run([sys.executable, "-m", "app.historical_data.membership_status", "--archive-root", str(root),
                           "--format", "text"], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 1 and "NO_HISTORY" in done.stdout and "survivorship UNAVAILABLE" in done.stdout


# ---- 33-38: production policy and capture untouched -----------------------------------------------------------

def unchanged(*paths):
    names = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", BASELINE, *paths], cwd=ROOT).decode().split()
    assert names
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


def test_daily_capture_and_archive_core_unchanged():
    unchanged("app/historical_data/daily_bar_capture.py", "app/historical_data/capture_runner.py",
              "app/historical_data/capture_lock.py", "app/historical_data/capture_status.py",
              "app/historical_data/store.py", "app/historical_data/models.py", "app/historical_data/validation.py",
              "app/historical_data/ingestion.py", "app/historical_data/universe_archive.py",
              "app/data", "app/backtesting")
