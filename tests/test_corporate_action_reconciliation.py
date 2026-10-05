"""Corporate Action Reconciliation V1: trust boundary, clocks, revisions, factors, replay, status."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import subprocess

import pytest

from app.backtesting.archives import ArchiveError
from app.backtesting.models import utc
from app.historical_data import ArchiveStore, HistoricalBarVersion
from app.historical_data.backtesting_adapter import archive_status
from app.historical_data.capture_lock import ArchiveLock
from app.historical_data.corporate_action_evidence import (
    TRUSTED_VERIFIERS, ActionEvidenceKind as K, ActionSourceCategory as C, AttestedCorporateAction,
    CorporateActionError, CorporateActionEvidence, CorporateActionReason as R, EvidenceState, attest, bonus_ratio,
    decide, price_basis_check, register_trusted_verifier, unregister_trusted_verifier)
from app.historical_data.corporate_action_ingest import (
    EXIT_CORRUPT, EXIT_NOT_REPLAYABLE, EXIT_REJECTED, ingest_evidence, load_receipt, load_receipts, main,
    parse_args, reconcile_symbol)
from app.historical_data.corporate_action_status import corporate_action_status
from app.historical_data.corporate_actions import CorporateActionLedger, details
from app.historical_data.market_archive import MarketArchive
from app.historical_data.membership import AvailabilityBasis as A
from app.historical_data.models import Reason, RecordType, VerificationStatus
from app.historical_data.store import ArchiveCorruptionError

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "0a27611"
NOW = datetime(2026, 10, 6, 6, 0, tzinfo=timezone.utc)
SYM = "TEST"
BAR_SOURCE = "VERIFIED_DAILY_CAPTURE"
DOCS = {}


class TrustedFixtureActionVerifier:
    """Test-only trusted verifier: every fact comes from the document bytes, never from evidence claims."""
    name = "TEST_FIXTURE_ACTION_VERIFIER"
    version = "fixture-1"

    def attest(self, evidence, document):
        data = json.loads(document)
        return dict(data, source_type="TEST_FIXTURE_OFFICIAL_NOTICE", basis="TEST_FIXTURE_DOCUMENT")


@pytest.fixture(autouse=True)
def trusted_fixture_verifier():
    register_trusted_verifier(TrustedFixtureActionVerifier())
    yield
    unregister_trusted_verifier(TrustedFixtureActionVerifier.name)


@pytest.fixture
def root(tmp_path):
    return tmp_path / "archive"


def at(text):
    return utc(datetime.fromisoformat(text))


def document_for(evidence, **overrides):
    announced = evidence.announced
    data = {"symbol": evidence.symbol, "exchange": evidence.exchange, "source": evidence.source,
            "action_ref": evidence.action_ref, "version": evidence.version, "action_type": evidence.action_type,
            "lifecycle": evidence.lifecycle.value, "ex_date": evidence.ex_date, "record_date": evidence.record_date,
            "ratio_from": evidence.ratio_from, "ratio_to": evidence.ratio_to, "cash_amount": evidence.cash_amount,
            "currency": evidence.currency, "rights_price": evidence.rights_price, "terms_verified": True,
            "announced": announced.isoformat() if announced else None,
            "announcement_basis": evidence.announcement_basis.value,
            "prior_effect_disproved": evidence.prior_effect_disproved}
    data.update(overrides)
    return json.dumps(data, sort_keys=True).encode()


def ev(action_type="SPLIT", *, ref="split-2025", version="v1", ex="2025-07-01", ratio=(1, 2),
       announced="2025-06-01T12:00:00+05:30", basis=A.OFFICIAL_PUBLICATION_TIMESTAMP, kind=K.HISTORICAL_SOURCE,
       category=C.OFFICIAL_EXCHANGE_FILING, retrieved=NOW - timedelta(hours=1), doc_overrides=None,
       source="NSE_FILINGS", **changes):
    if isinstance(announced, str) and basis == A.OFFICIAL_PUBLICATION_TIMESTAMP:
        announced = datetime.fromisoformat(announced)
    ratio_from, ratio_to = ratio if ratio else (None, None)
    values = dict(record_date=ex, source_reference="https://www.nseindia.com/fake-notice.pdf",
                  source_document_id="notice.pdf", source_document_sha256="ab" * 32)
    values.update(changes)
    evidence = CorporateActionEvidence(SYM, "NSE", source, category, kind, ref, version, action_type, ex,
                                       retrieved, announced=announced, announcement_basis=basis,
                                       ratio_from=ratio_from, ratio_to=ratio_to, **values)
    if kind != K.HISTORICAL_SOURCE:
        return evidence
    document = document_for(evidence, **(doc_overrides or {}))
    digest = hashlib.sha256(document).hexdigest()
    DOCS[digest] = document
    return replace(evidence, source_document_sha256=digest)


def trusted(evidence):
    return attest(TrustedFixtureActionVerifier.name, evidence, DOCS[evidence.source_document_sha256])


def ingest(root, *items, verify=True, **options):
    options.setdefault("now", NOW)
    items = [trusted(i) if verify and isinstance(i, CorporateActionEvidence) and i.evidence_kind == K.HISTORICAL_SOURCE
             else i for i in items]
    return ingest_evidence(root, items, **options)


def outcomes(receipt):
    return [(r["outcome"], r["reason"]) for r in receipt["results"]]


BASIS = {"verification_basis": "TEST_VERIFIED_DAILY_CAPTURE"}


def bar(day, open_, close, *, available=None):
    available = available or f"{day}T12:00:00+00:00"
    return HistoricalBarVersion(SYM, "NSE", BAR_SOURCE, "1d", day, open_, max(open_, close) + 1, min(open_, close) - 1,
                                close, 1000., "v1", VerificationStatus.VERIFIED_POINT_IN_TIME, observed_at=available,
                                available_at=available, price_basis="RAW_UNADJUSTED",
                                comparable_prices_verified=True, provenance_json=BASIS)


def add_bars(root, *bars):
    with ArchiveLock(root, purpose="test-bars"):
        result = MarketArchive(ArchiveStore(root)).ingest(list(bars), source=BAR_SOURCE, now=NOW)
    assert not result.rejected
    return result


def ledger(root):
    return CorporateActionLedger(ArchiveStore(root))


def verified_reconciled(root, evidence, pre_close, ex_open, *, ex=None):
    ingest(root, evidence)
    ex = ex or evidence.ex_date
    prev = (date.fromisoformat(ex) - timedelta(days=1)).isoformat()
    add_bars(root, bar(prev, pre_close, pre_close), bar(ex, ex_open, ex_open))
    receipt, code = reconcile_symbol(root, SYM, now=NOW)
    assert code == 0, receipt
    return receipt


# ---- 1-9 trust boundary --------------------------------------------------------------------------------------

def test_generic_local_file_cannot_create_verified_action(root, tmp_path):
    source = tmp_path / "actions.csv"
    source.write_text("symbol,action_type,action_ref,version,ex_date,announced_at,ratio_from,ratio_to\n"
                      "TEST,SPLIT,s1,v1,2025-07-01,2025-06-01T12:00:00+05:30,1,5\n")
    args = ["--archive-root", str(root), "--source-file", str(source), "--source", "NSE_FILINGS",
            "--source-category", "OFFICIAL_EXCHANGE_FILING"]
    assert main(args) == EXIT_REJECTED
    assert not (root / "records").exists()
    assert main(args + ["--record-unverified"]) == EXIT_NOT_REPLAYABLE
    (record,) = ledger(root).events(SYM)
    assert record.verification_status == VerificationStatus.UNVERIFIED and record.available_at is None
    assert details(record)["evidence_state"] == EvidenceState.UNVERIFIED.value
    assert ledger(root).known_as_of(SYM, NOW) == ()


def test_fake_official_source_url_cannot_verify(root):
    evidence = ev(source_reference="https://nsearchives.nseindia.com/corporate/OFFICIAL.pdf")
    receipt, code = ingest(root, evidence, verify=False)
    assert code == EXIT_REJECTED and outcomes(receipt) == [("REJECTED", R.TRUSTED_VERIFIER_ATTESTATION_REQUIRED)]


@pytest.mark.parametrize("category", [C.OFFICIAL_EXCHANGE_FILING, C.OFFICIAL_EXCHANGE_CORPORATE_ACTION_FEED])
def test_fake_nse_bse_category_cannot_verify(root, category):
    decision = decide(ev(category=category, source="BSE_FILINGS"), now=NOW)
    assert not decision.verified and decision.reasons[0] == R.TRUSTED_VERIFIER_ATTESTATION_REQUIRED


def test_trusted_fixture_verifier_verifies_announcement_and_terms(root):
    receipt, code = ingest(root, ev())
    assert code == 0 and outcomes(receipt) == [("ARCHIVED_VERIFIED", None)]
    (record,) = ledger(root).events(SYM)
    assert record.is_verified and details(record)["evidence_state"] == EvidenceState.VERIFIED_TERMS.value
    assert record.reconciliation_status == "UNRECONCILED"
    assert record.available_at == at("2025-06-01T12:00:00+05:30") == record.observed_at == record.announced_at


def test_trusted_verifier_missing_publication_proof_not_verified(root):
    decision = decide(trusted(ev(doc_overrides={"announced": None})), now=NOW)
    assert not decision.verified and R.PUBLICATION_AVAILABILITY_UNVERIFIED in decision.reasons
    assert decision.record.available_at is None


def test_trusted_verifier_missing_ex_date_is_announcement_only(root):
    receipt, code = ingest(root, ev(doc_overrides={"ex_date": None}))
    (record,) = ledger(root).events(SYM)
    assert record.is_verified and details(record)["evidence_state"] == EvidenceState.VERIFIED_ANNOUNCEMENT.value
    assert record.provenance["ex_date_status"] == "CLAIMED_UNVERIFIED"
    receipt, code = reconcile_symbol(root, SYM, now=NOW)
    assert outcomes(receipt) == [("NOT_RECONCILED", R.RECONCILIATION_PREREQUISITE)]


def test_trusted_verifier_unverified_terms_stay_announcement_only(root):
    decision = decide(trusted(ev(doc_overrides={"terms_verified": False})), now=NOW)
    assert decision.verified and decision.state == EvidenceState.VERIFIED_ANNOUNCEMENT
    assert R.TERMS_UNVERIFIED in decision.reasons


@pytest.mark.parametrize("override", [{"ratio_to": 5}, {"ex_date": "2025-07-02"}, {"symbol": "OTHER"},
                                      {"announced": "2025-05-01T12:00:00+05:30"}, {"action_type": "BONUS"},
                                      {"version": "v9"}, {"lifecycle": "CANCELLED"}])
def test_trusted_verifier_mismatch_rejected(root, override):
    receipt, code = ingest(root, ev(doc_overrides=override))
    assert code == EXIT_REJECTED and outcomes(receipt) == [("REJECTED", R.ATTESTATION_MISMATCH)]


def test_tampered_document_cannot_reuse_claimed_hash(root):
    evidence = ev()
    attested = attest(TrustedFixtureActionVerifier.name, evidence, document_for(evidence, ratio_to=2.0) + b" ")
    assert not decide(attested, now=NOW).verified


def test_unregistered_attestation_rejected(root):
    good = trusted(ev())
    forged = AttestedCorporateAction(good.evidence, replace(good.attestation, verifier_version="forged"))
    assert decide(forged, now=NOW).reasons == (R.UNTRUSTED_ATTESTATION,)
    with pytest.raises(CorporateActionError, match=R.UNTRUSTED_VERIFIER):
        attest("NSE_OFFICIAL", ev(), DOCS[ev().source_document_sha256])
    unregister_trusted_verifier(TrustedFixtureActionVerifier.name)
    assert decide(good, now=NOW).reasons == (R.UNTRUSTED_ATTESTATION,)


def test_production_has_no_trusted_verifier():
    unregister_trusted_verifier(TrustedFixtureActionVerifier.name)
    assert TRUSTED_VERIFIERS == {}


def test_current_yahoo_action_stays_current_only(root):
    yahoo = ev(kind=K.CURRENT_SNAPSHOT, category=C.CURRENT_PROVIDER_SNAPSHOT, source_document_sha256=None,
               announced=None, basis=A.UNKNOWN)
    receipt, code = ingest(root, yahoo)
    assert code == EXIT_NOT_REPLAYABLE and outcomes(receipt) == [("ARCHIVED_CURRENT_ONLY", None)]
    (record,) = ledger(root).events(SYM)
    assert record.verification_status == VerificationStatus.CURRENT_ONLY_UNVERIFIED
    assert (record.announced_at, record.observed_at, record.available_at) == (None, None, None)
    with pytest.raises(ArchiveError, match=Reason.RECONCILIATION_UNVERIFIED):
        ledger(root).adjustment_factor(SYM, NOW, after="2025-01-01", through="2025-12-31")
    with pytest.raises(CorporateActionError, match=R.CURRENT_SNAPSHOT_NOT_HISTORICAL):
        decide(replace(yahoo, evidence_kind=K.HISTORICAL_SOURCE, source_document_sha256="ab" * 32), now=NOW)


# ---- 10-18 factors --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("ratio,pre,ex_open,expected", [((1, 5), 1000., 201., .2), ((1, 2), 1000., 497., .5)])
def test_split_factor(root, ratio, pre, ex_open, expected):
    verified_reconciled(root, ev(ratio=ratio), pre, ex_open)
    assert ledger(root).adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31") == pytest.approx(expected)


def test_bonus_one_for_one_factor(root):
    assert bonus_ratio(1, 1) == (1.0, 2.0)
    verified_reconciled(root, ev("BONUS", ref="bonus-1", ratio=bonus_ratio(1, 1)), 3000., 1490.)
    assert ledger(root).adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31") == .5


def test_sequential_split_and_bonus(root):
    verified_reconciled(root, ev(ratio=(1, 5)), 1000., 200.)
    verified_reconciled(root, ev("BONUS", ref="bonus-1", ex="2025-09-01", announced="2025-08-01T12:00:00+05:30",
                                 ratio=(1, 2)), 200., 101.)
    book = ledger(root)
    assert book.adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-12-31") == pytest.approx(.1)
    assert book.adjustment_factor(SYM, NOW, after="2025-07-01", through="2025-12-31") == pytest.approx(.5)


def test_same_day_split_and_bonus(root):
    ingest(root, ev(ratio=(1, 5)), ev("BONUS", ref="bonus-1", ratio=(1, 2)))
    add_bars(root, bar("2025-06-30", 1000., 1000.), bar("2025-07-01", 100., 100.))
    receipt, code = reconcile_symbol(root, SYM, now=NOW)
    # Each action alone contradicts the combined 0.1 price move: neither may reconcile on price basis.
    assert {r["reason"] for r in receipt["results"]} == {R.RECONCILIATION_CONTRADICTED}
    with pytest.raises(ArchiveError, match=Reason.RECONCILIATION_UNVERIFIED):
        ledger(root).adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31")


def test_dividend_never_enters_factor(root):
    verified_reconciled(root, ev(ratio=(1, 2)), 1000., 500.)
    receipt, code = ingest(root, ev("DIVIDEND", ref="div-1", ratio=None, cash_amount=10., currency="INR",
                                    payment_date="2025-07-20"))
    assert code == 0
    book = ledger(root)
    assert book.adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31") == .5
    (dividend,) = book.dividends_as_of(SYM, NOW)
    assert (dividend.cash_amount, dividend.currency, details(dividend)["payment_date"]) == (10., "INR", "2025-07-20")
    assert details(dividend)["adjustment_support"] == "NOT_A_PRICE_FACTOR_TOTAL_RETURN_FUTURE_WORK"
    assert book.dividends_as_of(SYM, "2025-05-01T00:00:00+00:00") == ()
    receipt, _ = reconcile_symbol(root, SYM, now=NOW)
    assert all(r["outcome"] != "ARCHIVED_RECONCILED" for r in receipt["results"])


def test_rights_never_enters_factor(root):
    receipt, code = ingest(root, ev("RIGHTS", ref="rights-1", ratio=(10, 11), rights_price=50., currency="INR"))
    assert code == 0
    book = ledger(root)
    (record,) = book.events(SYM)
    assert details(record)["adjustment_support"] == "UNSUPPORTED_V1_NO_THEORETICAL_EX_RIGHTS"
    assert details(record)["rights_price"] == 50.
    assert book.adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31") == 1.0
    add_bars(root, bar("2025-06-30", 100., 100.), bar("2025-07-01", 90., 90.))
    assert reconcile_symbol(root, SYM, now=NOW)[0]["results"][0]["outcome"] == "NOTHING_TO_RECONCILE"


def test_unreconciled_split_fails_adjustment(root):
    ingest(root, ev(ratio=(1, 5)))
    with pytest.raises(ArchiveError, match=Reason.RECONCILIATION_UNVERIFIED):
        ledger(root).adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31")


def test_reconciliation_rejects_price_moves_contradicting_terms(root):
    ingest(root, ev(ratio=(1, 5)))
    add_bars(root, bar("2025-06-30", 1000., 1000.), bar("2025-07-01", 990., 990.))
    receipt, code = reconcile_symbol(root, SYM, now=NOW)
    assert outcomes(receipt) == [("NOT_RECONCILED", R.RECONCILIATION_CONTRADICTED)]


def test_reconciliation_needs_verified_bars(root):
    ingest(root, ev(ratio=(1, 5)))
    receipt, code = reconcile_symbol(root, SYM, now=NOW)
    assert outcomes(receipt) == [("NOT_RECONCILED", R.RECONCILIATION_BARS_UNAVAILABLE)]


def test_small_ratio_is_inconclusive(root):
    ingest(root, ev("BONUS", ref="b", ratio=bonus_ratio(1, 10)))
    add_bars(root, bar("2025-06-30", 1000., 1000.), bar("2025-07-01", 909., 909.))
    record = ledger(root).events(SYM)[0]
    assert price_basis_check(ArchiveStore(root), record, at=NOW).reason == R.RECONCILIATION_INCONCLUSIVE


def test_future_action_invisible_earlier(root):
    verified_reconciled(root, ev(ratio=(1, 2)), 1000., 500.)
    book = ledger(root)
    assert book.known_as_of(SYM, "2025-05-31T00:00:00+00:00") == ()
    assert book.resolved_as_of(SYM, "2025-05-31T00:00:00+00:00") == ()
    with pytest.raises(ArchiveError, match=Reason.RECONCILIATION_UNVERIFIED):
        book.adjustment_factor(SYM, "2025-05-31T00:00:00+00:00", after="2025-05-01", through="2025-07-31")


def test_announcement_before_ex_date_does_not_apply_factor_early(root):
    verified_reconciled(root, ev(ratio=(1, 2)), 1000., 500.)
    book = ledger(root)
    t = "2025-06-15T00:00:00+00:00"
    assert len(book.known_as_of(SYM, t)) == 1
    assert book.adjustment_factor(SYM, t, after="2025-05-01", through="2025-06-14") == 1.0
    # Window containing the ex date while only the announcement (not reconciliation) is known: fail closed.
    with pytest.raises(ArchiveError, match=Reason.RECONCILIATION_UNVERIFIED):
        book.adjustment_factor(SYM, t, after="2025-05-01", through="2025-07-31")
    assert book.adjustment_factor(SYM, NOW, after="2025-05-01", through="2025-07-31") == .5


# ---- 19-25 revisions, cancellations, clocks ------------------------------------------------------------------

def test_correction_invisible_before_its_availability(root):
    original = ev(ratio=(1, 2))
    correction = ev(ratio=(1, 5), version="v2", revision_of="v1", announced="2025-06-10T12:00:00+05:30")
    receipt, code = ingest(root, original, correction)
    assert code == 0, receipt
    book = ledger(root)
    (before,) = book.resolved_as_of(SYM, "2025-06-05T00:00:00+00:00")
    (after,) = book.resolved_as_of(SYM, "2025-06-11T00:00:00+00:00")
    assert before.record.ratio_to == 2 and after.record.ratio_to == 5 and len(after.superseded) == 1
    add_bars(root, bar("2025-06-30", 1000., 1000.), bar("2025-07-01", 200., 200.))
    assert reconcile_symbol(root, SYM, now=NOW)[1] == 0
    assert book.adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31") == pytest.approx(.2)


def test_correction_must_be_explicit_and_later(root):
    ingest(root, ev())
    receipt, _ = ingest(root, ev(ratio=(1, 5), version="v2"))
    assert outcomes(receipt) == [("CONFLICT", R.UNEXPLAINED_REVISION)]
    receipt, _ = ingest(root, ev(ratio=(1, 5), version="v2", revision_of="v1"))
    assert outcomes(receipt) == [("CONFLICT", R.REVISION_ORDER_INVALID)]
    receipt, _ = ingest(root, ev(ratio=(1, 5), version="v3", revision_of="v7", announced="2025-06-20T12:00:00+05:30"))
    assert outcomes(receipt) == [("CONFLICT", R.REVISION_TARGET_MISSING)]


def test_cancellation_before_ex_date_means_action_never_applied(root):
    ingest(root, ev(ratio=(1, 2)))
    cancel = ev(ratio=(1, 2), version="v2", revision_of="v1", lifecycle="CANCELLED",
                announced="2025-06-20T12:00:00+05:30")
    receipt, code = ingest(root, cancel)
    assert code == 0, receipt
    assert outcomes(ingest(root, cancel)[0]) == [("DUPLICATE_VERIFIED", None)]
    add_bars(root, bar("2025-06-30", 1000., 1000.), bar("2025-07-01", 1001., 1001.))
    book = ledger(root)
    assert len(book.events(SYM)) == 2
    (before,) = book.resolved_as_of(SYM, "2025-06-10T00:00:00+00:00")
    (after,) = book.resolved_as_of(SYM, "2025-06-21T00:00:00+00:00")
    assert before.state == EvidenceState.VERIFIED_TERMS.value and after.state == EvidenceState.CANCELLED.value
    for t in ("2025-06-21T00:00:00+00:00", NOW):
        assert book.adjustment_factor(SYM, t, after="2025-06-01", through="2025-07-31") == 1.0
    assert reconcile_symbol(root, SYM, now=NOW)[0]["results"][0]["outcome"] == "NOTHING_TO_RECONCILE"
    with pytest.raises(CorporateActionError, match=R.REVISION_TARGET_MISSING):
        decide(ev(lifecycle="CANCELLED"), now=NOW)


def test_cancellation_after_ex_date_before_reconciliation_fails_closed(root):
    ingest(root, ev(ratio=(1, 2)))
    cancel = ev(ratio=(1, 2), version="v2", revision_of="v1", lifecycle="CANCELLED",
                announced="2025-07-03T12:00:00+05:30")
    receipt, code = ingest(root, cancel)
    assert outcomes(receipt) == [("CONFLICT", R.EFFECTIVE_HISTORY_REVISION)]
    with pytest.raises(ArchiveError, match=Reason.RECONCILIATION_UNVERIFIED):
        ledger(root).adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31")


def test_cancellation_after_reconciled_ex_date_never_erases_factor(root):
    verified_reconciled(root, ev(ratio=(1, 2)), 1000., 500.)
    bars = (root / "records" / RecordType.BAR.value / f"{SYM}.jsonl").read_bytes()
    for announced in ("2025-07-01T08:00:00+05:30", "2025-08-01T12:00:00+05:30"):
        cancel = ev(ratio=(1, 2), version="v2", revision_of="v1", lifecycle="CANCELLED", announced=announced)
        receipt, code = ingest(root, cancel)
        assert code == EXIT_REJECTED
        assert outcomes(receipt) == [("CONFLICT", R.EFFECTIVE_HISTORY_REVISION)]
    book = ledger(root)
    assert len(book.events(SYM)) == 2
    assert book.adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31") == .5
    assert (root / "records" / RecordType.BAR.value / f"{SYM}.jsonl").read_bytes() == bars
    assert archive_status(ArchiveStore(root), [SYM], NOW)[SYM]["corporate_actions"] == "VERIFIED_RECONCILIATION"


def test_cancellation_after_ex_date_claiming_prior_cancellation_needs_trusted_proof(root):
    verified_reconciled(root, ev(ratio=(1, 2)), 1000., 500.)
    claim = ev(ratio=(1, 2), version="v2", revision_of="v1", lifecycle="CANCELLED",
               announced="2025-08-01T12:00:00+05:30", prior_effect_disproved=True,
               doc_overrides={"prior_effect_disproved": False})
    receipt, code = ingest(root, claim)
    assert code == EXIT_REJECTED and outcomes(receipt) == [("REJECTED", R.ATTESTATION_MISMATCH)]
    receipt, code = ingest(root, claim, verify=False, allow_unverified=True)
    assert outcomes(receipt) == [("ARCHIVED_UNVERIFIED", None)]
    assert details([r for r in ledger(root).events(SYM) if not r.is_verified][0])["prior_effect_disproved"] is False
    assert ledger(root).adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31") == .5
    proven = ev(ratio=(1, 2), version="v3", revision_of="v1", lifecycle="CANCELLED",
                announced="2025-08-02T12:00:00+05:30", prior_effect_disproved=True)
    receipt, code = ingest(root, proven)
    assert code == 0, receipt
    book = ledger(root)
    assert book.adjustment_factor(SYM, "2025-08-01T00:00:00+00:00", after="2025-06-01", through="2025-07-31") == .5
    assert book.adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31") == 1.0


def test_correction_to_future_ex_date_does_not_alter_completed_action(root):
    verified_reconciled(root, ev(ratio=(1, 2)), 1000., 500.)
    moved = ev(ratio=(1, 2), version="v2", revision_of="v1", ex="2025-09-01", announced="2025-08-01T12:00:00+05:30")
    receipt, code = ingest(root, moved)
    assert outcomes(receipt) == [("CONFLICT", R.EFFECTIVE_HISTORY_REVISION)]
    book = ledger(root)
    assert book.adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31") == .5
    assert book.adjustment_factor(SYM, NOW, after="2025-07-31", through="2025-12-31") == 1.0


def test_correction_to_ex_date_before_effect_is_causal(root):
    ingest(root, ev(ratio=(1, 2)))
    moved = ev(ratio=(1, 2), version="v2", revision_of="v1", ex="2025-07-15", announced="2025-06-20T12:00:00+05:30")
    receipt, code = ingest(root, moved)
    assert code == 0, receipt
    book = ledger(root)
    (before,) = book.resolved_as_of(SYM, "2025-06-10T00:00:00+00:00")
    (after,) = book.resolved_as_of(SYM, "2025-06-21T00:00:00+00:00")
    assert (before.record.ex_date, after.record.ex_date) == ("2025-07-01", "2025-07-15")
    add_bars(root, bar("2025-07-14", 1000., 1000.), bar("2025-07-15", 500., 500.))
    assert reconcile_symbol(root, SYM, now=NOW)[1] == 0
    assert book.adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-10") == 1.0
    assert book.adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31") == .5


def test_ledger_fails_closed_on_stored_effective_history_conflict(root):
    verified_reconciled(root, ev(ratio=(1, 2)), 1000., 500.)
    cancel = decide(trusted(ev(ratio=(1, 2), version="v2", revision_of="v1", lifecycle="CANCELLED",
                               announced="2025-08-01T12:00:00+05:30")), now=NOW).record
    with ArchiveLock(root, purpose="test-bypass"):
        assert ledger(root).ingest([cancel], source=cancel.source, now=NOW).accepted
    book = ledger(root)
    assert book.adjustment_factor(SYM, "2025-07-15T00:00:00+00:00", after="2025-06-01", through="2025-07-31") == .5
    with pytest.raises(ArchiveError, match="CORPORATE_ACTION_EFFECTIVE_HISTORY_CONFLICT"):
        book.adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31")
    assert book.adjustment_factor(SYM, NOW, after="2025-07-31", through="2025-12-31") == 1.0
    report = corporate_action_status(root, [SYM], at=NOW)
    assert report["status"] == "CONFLICT" and report["symbols"][0]["effective_history_conflicts"]
    channel = archive_status(ArchiveStore(root), [SYM], NOW)[SYM]["corporate_actions"]
    assert channel == "CORPORATE_ACTION_EFFECTIVE_HISTORY_CONFLICT"


def test_duplicate_is_idempotent(root):
    first, _ = ingest(root, ev())
    second, code = ingest(root, ev())
    assert code == 0 and outcomes(second) == [("DUPLICATE_VERIFIED", None)]
    assert len(ledger(root).events(SYM)) == 1


def test_same_identity_changed_terms_conflicts(root):
    ingest(root, ev())
    receipt, code = ingest(root, ev(ratio=(1, 5)))
    assert code == EXIT_REJECTED and outcomes(receipt) == [("CONFLICT", Reason.DUPLICATE_IDENTITY_CONFLICT)]
    assert ledger(root).events(SYM)[0].ratio_to == 2


def test_raw_bars_never_rewritten(root):
    verified_reconciled(root, ev(ratio=(1, 2)), 1000., 500.)
    path = root / "records" / RecordType.BAR.value / f"{SYM}.jsonl"
    before = path.read_bytes()
    archive_before = MarketArchive(ArchiveStore(root)).to_bar_archive(SYM)
    ledger(root).adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31")
    reconcile_symbol(root, SYM, now=NOW)
    assert path.read_bytes() == before
    assert MarketArchive(ArchiveStore(root)).to_bar_archive(SYM) == archive_before
    closes = [b.close for b in MarketArchive(ArchiveStore(root)).versions(SYM)]
    assert closes == [1000., 500.]


def test_retrieval_time_never_availability(root):
    evidence = ev(announced=None, basis=A.UNKNOWN, doc_overrides={"announced": None},
                  retrieved=datetime(2025, 6, 2, tzinfo=timezone.utc))
    decision = decide(trusted(evidence), now=NOW)
    assert not decision.verified and decision.record.available_at is None
    late = decide(trusted(ev(retrieved=datetime(2025, 5, 1, tzinfo=timezone.utc))), now=NOW)
    assert not late.verified and R.PUBLISHED_AFTER_RETRIEVAL in late.reasons
    ok = decide(trusted(ev(retrieved=datetime(2026, 1, 1, tzinfo=timezone.utc))), now=NOW)
    assert ok.record.available_at == at("2025-06-01T12:00:00+05:30")


def test_ingestion_time_never_availability(root):
    ingest(root, ev(), now=NOW)
    (record,) = ledger(root).events(SYM)
    assert record.ingested_at == NOW and record.available_at != NOW and record.available_at < NOW


def test_ex_date_never_availability_and_date_only_is_end_of_ist_day(root):
    decision = decide(trusted(ev(announced=date(2025, 6, 1), basis=A.OFFICIAL_PUBLICATION_DATE)), now=NOW)
    assert decision.record.available_at == at("2025-06-01T23:59:59.999999+05:30")
    assert decision.record.announced_at == at("2025-06-01T00:00:00+05:30")
    assert decision.record.available_at.date() != date.fromisoformat(decision.record.ex_date)


def test_future_publication_rejected(root):
    future = ev(announced="2026-12-01T12:00:00+05:30", retrieved=NOW)
    receipt, code = ingest(root, future)
    assert code == EXIT_REJECTED and not ledger(root).events(SYM)


# ---- 26-30 CLI, receipts, corruption, status ------------------------------------------------------------------

def test_generic_cli_has_no_trust_bypass(tmp_path, root):
    options = {a for action in parse_args(["--source-file", "x.json"]).__dict__ for a in [action]}
    assert options - {"record_unverified"} == {"archive_root", "source_file", "reconcile_symbol", "exchange", "source",
        "source_category", "source_reference", "source_document_id", "retrieved_at", "dry_run"}
    assert not {o for o in options - {"record_unverified"}
                if any(w in o for w in ("trust", "force", "verif", "official", "attest", "confirm"))}
    source = tmp_path / "a.json"
    source.write_text(json.dumps({"schema": "corporate-action-source-v1", "source": "NSE_FILINGS",
                                  "source_category": "OFFICIAL_EXCHANGE_FILING", "verifier": "NSE",
                                  "actions": [{"symbol": "TEST", "action_type": "SPLIT", "action_ref": "s",
                                               "version": "v1", "ex_date": "2025-07-01"}]}))
    assert main(["--archive-root", str(root), "--source-file", str(source)]) == EXIT_REJECTED
    source.write_text(json.dumps({"schema": "corporate-action-source-v1", "source": "NSE_FILINGS",
                                  "source_category": "OFFICIAL_EXCHANGE_FILING",
                                  "actions": [{"symbol": "TEST", "action_type": "SPLIT", "action_ref": "s",
                                               "version": "v1", "ex_date": "2025-07-01", "ratio_from": 1,
                                               "ratio_to": 2, "verification_status": "VERIFIED_POINT_IN_TIME"}]}))
    assert main(["--archive-root", str(root), "--source-file", str(source), "--record-unverified"]) == EXIT_REJECTED
    assert not (root / "records").exists()
    for flag in ("--trusted", "--force-verified", "--official-confirmed"):
        with pytest.raises(SystemExit):
            parse_args(["--source-file", "x.json", flag])


def test_cli_validates_schema_before_writing(tmp_path, root):
    source = tmp_path / "a.csv"
    source.write_text("symbol,action_type,action_ref,version\nTEST,SPLIT,s,v1\n")
    assert main(["--archive-root", str(root), "--source-file", str(source), "--source", "X",
                 "--source-category", "OFFICIAL_EXCHANGE_FILING", "--record-unverified"]) == EXIT_REJECTED
    assert not root.exists()


def test_receipt_checksum(root):
    receipt, _ = ingest(root, ev())
    path = root / receipt["receipt_path"]
    assert load_receipt(path)["counts"] == {"ARCHIVED_VERIFIED": 1}
    path.write_text(path.read_text().replace("ARCHIVED_VERIFIED", "ARCHIVED_VERIFIEX"))
    with pytest.raises(ArchiveCorruptionError):
        load_receipts(root)


def test_corrupt_archive_fails_closed(root, tmp_path):
    ingest(root, ev())
    path = root / "records" / RecordType.CORPORATE_ACTION.value / f"{SYM}.jsonl"
    path.write_bytes(path.read_bytes().replace(b'"ratio_to":2.0', b'"ratio_to":3.0', 1))
    with pytest.raises(ArchiveCorruptionError):
        ingest(root, ev("DIVIDEND", ref="d", ratio=None, cash_amount=1., currency="INR"))
    assert corporate_action_status(root, [SYM], at=NOW)["status"] == "CORRUPT"
    with pytest.raises(ArchiveCorruptionError):
        reconcile_symbol(root, SYM, now=NOW)
    source = tmp_path / "a.csv"
    source.write_text("symbol,action_type,action_ref,version,ex_date,ratio_from,ratio_to\nTEST,SPLIT,x,v1,2025-07-01,1,2\n")
    assert main(["--archive-root", str(root), "--source-file", str(source), "--source", "X",
                 "--source-category", "USER_SUPPLIED_UNOFFICIAL", "--record-unverified"]) == EXIT_CORRUPT


def test_status_distinguishes_verified_from_reconciled(root):
    ingest(root, ev(ratio=(1, 2)))
    report = corporate_action_status(root, [SYM], at=NOW, start="2025-06-01", end="2025-07-31")["symbols"][0]
    assert (report["verified_announcements"], report["verified_reconciled"]) == (1, 0)
    assert report["status"] == "UNRECONCILED" and report["adjustment_factor"]["safe"] is False
    add_bars(root, bar("2025-06-30", 1000., 1000.), bar("2025-07-01", 500., 500.))
    reconcile_symbol(root, SYM, now=NOW)
    report = corporate_action_status(root, [SYM], at=NOW, start="2025-06-01", end="2025-07-31")["symbols"][0]
    assert (report["verified_announcements"], report["verified_reconciled"]) == (1, 1)
    assert report["status"] == "HEALTHY" and report["adjustment_factor"] == {"safe": True, "factor": .5}


def test_status_flags_unresolved_split_bonus_and_states(root):
    assert corporate_action_status(root, [SYM], at=NOW)["status"] == "NO_HISTORY"
    ingest(root, ev("BONUS", ref="b", ratio=(1, 2)), verify=False, allow_unverified=True)
    report = corporate_action_status(root, [SYM], at=NOW)
    row = report["symbols"][0]
    assert report["status"] == "UNRECONCILED" and row["unreconciled_share_count_actions"] == 1
    assert row["share_count_actions"][0]["known_at_T"] is False
    ingest(root, ev(ratio=(1, 5)), ev(ratio=(1, 9)))
    assert corporate_action_status(root, [SYM], at=NOW)["status"] == "CONFLICT"
    before = sorted(p.read_bytes() for p in root.rglob("*") if p.is_file())
    corporate_action_status(root, [SYM], at=NOW, start="2025-01-01", end="2025-12-31")
    assert sorted(p.read_bytes() for p in root.rglob("*") if p.is_file()) == before


# ---- 31-33 replay integration --------------------------------------------------------------------------------

def test_replay_integration_with_reconciled_action(root):
    verified_reconciled(root, ev(ratio=(1, 2)), 1000., 500.)
    store = ArchiveStore(root)
    assert archive_status(store, [SYM], NOW)[SYM]["corporate_actions"] == "VERIFIED_RECONCILIATION"
    # Before the reconciliation is available (ex-date bar not yet captured) the channel fails closed.
    early = "2025-07-01T06:00:00+00:00"
    assert archive_status(store, [SYM], early)[SYM]["corporate_actions"] == Reason.RECONCILIATION_UNVERIFIED


def test_replay_rejects_unreconciled_action(root):
    ingest(root, ev(ratio=(1, 2)))
    add_bars(root, bar("2025-06-30", 1000., 1000.), bar("2025-07-01", 500., 500.))
    assert archive_status(ArchiveStore(root), [SYM], NOW)[SYM]["corporate_actions"] == Reason.RECONCILIATION_UNVERIFIED


def test_point_in_time_visibility(root):
    verified_reconciled(root, ev(ratio=(1, 2)), 1000., 500.)
    book = ledger(root)
    states = {t: [a.state for a in book.resolved_as_of(SYM, t)] for t in
              ("2025-05-01T00:00:00+00:00", "2025-06-15T00:00:00+00:00", "2025-07-02T00:00:00+00:00")}
    assert states == {"2025-05-01T00:00:00+00:00": [], "2025-06-15T00:00:00+00:00": ["VERIFIED_TERMS"],
                      "2025-07-02T00:00:00+00:00": ["VERIFIED_RECONCILIATION"]}
    recon = [r for r in book.events(SYM) if r.reconciliation_status == "VERIFIED_RECONCILIATION"][0]
    assert recon.available_at == at("2025-07-01T12:00:00+00:00")


def test_unverified_claim_covered_by_reconciled_action_does_not_block(root):
    verified_reconciled(root, ev(ratio=(1, 2)), 1000., 500.)
    yahoo = ev(kind=K.CURRENT_SNAPSHOT, category=C.CURRENT_PROVIDER_SNAPSHOT, source_document_sha256=None,
               ref="yahoo-split", announced=None, basis=A.UNKNOWN, source="YAHOO")
    ingest(root, yahoo)
    book = ledger(root)
    assert book.adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31") == .5
    other = replace(yahoo, action_ref="yahoo-other", ex_date="2025-07-10")
    ingest(root, other)
    with pytest.raises(ArchiveError, match=Reason.RECONCILIATION_UNVERIFIED):
        book.adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31")


def test_duplicate_reconciled_actions_across_sources_fail_closed(root):
    verified_reconciled(root, ev(ratio=(1, 2)), 1000., 500.)
    bse = ev(ratio=(1, 2), source="BSE_FILINGS")
    ingest(root, bse)
    reconcile_symbol(root, SYM, now=NOW)
    with pytest.raises(ArchiveError, match="CORPORATE_ACTION_DUPLICATE_ACROSS_SOURCES"):
        ledger(root).adjustment_factor(SYM, NOW, after="2025-06-01", through="2025-07-31")


# ---- 34-40 unchanged policies ---------------------------------------------------------------------------------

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


def test_daily_capture_and_archive_core_unchanged():
    unchanged("app/historical_data/daily_bar_capture.py", "app/historical_data/capture_runner.py",
              "app/historical_data/capture_lock.py", "app/historical_data/capture_status.py",
              "app/historical_data/capture_schedule.py", "app/historical_data/store.py",
              "app/historical_data/models.py", "app/historical_data/validation.py",
              "app/historical_data/ingestion.py", "app/historical_data/market_archive.py", "app/data", "app/backtesting")
