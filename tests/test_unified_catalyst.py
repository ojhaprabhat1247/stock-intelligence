from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.analysis.catalyst_engine import CatalystEvent
from app.analysis.unified_catalyst import (
    EventRelationship, SourceBatch, UnifiedCatalystService, aggregate_catalysts,
)
from app.catalysts.schemas import RawAnnouncement
from app.analysis.decision_engine import (
    DecisionChannel, HORIZON_WEIGHTS, SHORT_TERM, _build_horizon_forecast,
)

NOW = datetime(2026, 9, 19, tzinfo=timezone.utc)


def event(key="one", direction="POSITIVE", **metadata):
    return CatalystEvent(key, "CONTRACT_WIN", direction, 55, 72,
                         NOW - timedelta(days=1), "NSE", metadata={"symbol": "BEL", **metadata})


def aggregate(*events, historical=False, cutoff=NOW):
    return aggregate_catalysts((SourceBatch("NSE_ANNOUNCEMENT", tuple(events)),),
                              as_of=cutoff, historical=historical)


@pytest.mark.parametrize("seconds,available", [(-1, False), (0, True), (1, True)])
def test_publication_boundary(seconds, available):
    e = event(historical_replay_supported=True)
    assert aggregate(e, historical=True,
                     cutoff=e.published_at + timedelta(seconds=seconds)).available is available


def test_unproven_historical_snapshot_is_rejected():
    result = aggregate(event(), historical=True)
    assert not result.available
    assert result.metadata["discarded_events"][0]["reason"] == "HISTORICAL_SNAPSHOT_UNSUPPORTED"


def test_first_seen_after_analysis_is_unusable():
    assert not aggregate(event(first_seen_at=(NOW + timedelta(seconds=1)).isoformat())).available


@pytest.mark.parametrize("field,direction", [("supersedes_event_id", "POSITIVE"),
                                             ("cancels_event_id", "NEGATIVE")])
def test_revision_resolves_original_instead_of_adding_vote(field, direction):
    original = event("original", event_value=500)
    correction = replace(event("revision", direction, event_value=50,
        relationship=asdict(EventRelationship(**{field: "original"}))), published_at=NOW)
    result = aggregate(correction, original)
    assert result.metadata["effective_event_ids"] == ["revision"]
    assert len(result.metadata["input_events"]) == 2
    assert (result.score > 50) is (direction == "POSITIVE")


def test_future_correction_does_not_erase_original():
    original = event("original", historical_replay_supported=True)
    correction = replace(event("revision", historical_replay_supported=True,
        relationship={"supersedes_event_id": "original"}), published_at=NOW + timedelta(days=1))
    assert aggregate(original, correction, historical=True).metadata["effective_event_ids"] == ["original"]


def test_unresolved_relationship_is_audited_and_not_scored():
    result = aggregate(event(relationship={"cancels_event_id": "absent"}))
    assert not result.available
    assert result.metadata["discarded_events"][0]["reason"] == "UNRESOLVED_RELATIONSHIP"


def test_repeated_delivery_is_invariant():
    e = event()
    single, repeated = aggregate(e), aggregate(e, e, e)
    assert (single.score, single.confidence) == (repeated.score, repeated.confidence)
    assert repeated.metadata["event_count"] == 1


def test_conflicting_id_stays_unusable_even_with_third_copy():
    first = event(event_value=500)
    result = aggregate(first, event(event_value=50), first)
    assert not result.available


def test_explicit_economic_group_contributes_once():
    first = event("a", relationship={"economic_event_id": "contract-1"})
    copy = replace(first, event_id="b", published_at=NOW)
    result = aggregate(first, copy)
    assert result.metadata["event_count"] == 1
    assert result.score == aggregate(first).score


def test_unrelated_orders_preserved_without_claiming_independence():
    result = aggregate(event("a"), event("b"))
    assert result.metadata["event_count"] == 2
    assert result.metadata["independence_proven"] is False


@pytest.mark.parametrize("directions", [("POSITIVE", "POSITIVE"), ("POSITIVE", "NEGATIVE"),
                                        ("NEGATIVE", "POSITIVE")])
def test_sources_share_one_aggregation_with_contribution_audit(directions):
    first = replace(event("r", directions[0]), event_type="RESULTS")
    result = aggregate_catalysts((SourceBatch("RESULTS", (first,)),
        SourceBatch("NSE_ANNOUNCEMENT", (event("a", directions[1]),))), as_of=NOW)
    assert result.metadata["event_count"] == 2
    assert set(result.metadata["source_contributions"]) == {"RESULTS", "NSE_ANNOUNCEMENT"}
    assert result.metadata["prediction_probability"] is None
    if len(set(directions)) == 2:
        assert result.metadata["evidence_state"] == "BALANCED_OR_CONTRADICTORY_EVIDENCE"


@pytest.mark.parametrize("bad", [None,
                                  replace(event(), materiality=float("nan")),
                                  replace(event(), published_at=None)])
def test_malformed_events_do_not_crash(bad):
    result = aggregate(bad)
    assert not result.available


def test_stale_event_preserves_engine_decay():
    recent = aggregate(event())
    stale = aggregate(replace(event(), published_at=NOW - timedelta(days=1000)))
    assert (stale.score or 50) <= recent.score
    assert stale.confidence <= recent.confidence


class Provider:
    def __init__(self, records=(), fail=False):
        self.records, self.fail = records, fail
    def get(self, symbol):
        if self.fail:
            raise RuntimeError("provider down")
        return self.records


def raw(title="Bagging/Receiving of orders/contracts", description=None):
    return RawAnnouncement("BEL", "NSE", title, NOW - timedelta(days=1),
                           description=description, exchange_reference="1")


@pytest.mark.parametrize("provider,state", [
    (Provider(), "CHECKED_NO_EVENTS"),
    (Provider(fail=True), "PROVIDER_UNAVAILABLE"),
    (Provider((raw(),)), "VALID_EVIDENCE"),
])
def test_provider_states(provider, state):
    result = UnifiedCatalystService(provider).analyze("BEL")
    assert result.metadata["provider_states"]["NSE_ANNOUNCEMENT"]["state"] == state


def test_results_failure_does_not_erase_valid_announcements():
    result = UnifiedCatalystService(Provider((raw(),))).analyze("BEL", None)
    assert result.available
    assert result.metadata["provider_states"]["RESULTS"]["state"] == "PROVIDER_UNAVAILABLE"


def history():
    return SimpleNamespace(symbol="BEL", source="NSE_OFFICIAL_FILINGS",
        source_timestamp=NOW - timedelta(days=2), quarterly=tuple(
            SimpleNamespace(period=f"Q{i}", revenue=100+i*20, pat=10+i*3, eps=1+i)
            for i in range(5)))


def test_announcement_failure_preserves_results_and_semantics():
    result = UnifiedCatalystService(Provider(fail=True)).analyze("BEL", history())
    assert result.available
    metadata = result.metadata["events"][0]["metadata"]
    assert metadata["expectation_surprise_available"] is False
    assert metadata["historical_replay_supported"] is False
    assert metadata["evidence_semantics"] == "DISCLOSED_FINANCIAL_CHANGE_NOT_QUALITY_SCORE"
    assert metadata["publication_time_verified"] is False


def test_live_providers_are_not_used_as_historical_snapshots():
    result = UnifiedCatalystService(Provider((raw(),))).analyze("BEL", history(), as_of=NOW)
    assert not result.available
    assert result.metadata["provider_states"]["NSE_ANNOUNCEMENT"]["state"] == "EVENTS_UNUSABLE"


@pytest.mark.parametrize("description", ["Quarterly financial results",
    "Quarterly results. Company received new orders worth Rs 900 crore."])
def test_results_and_mixed_filings_excluded_with_visible_limitation(description):
    result = UnifiedCatalystService(Provider((raw("Financial Results", description),))).analyze("BEL")
    assert not result.available
    audit = result.metadata["provider_states"]["NSE_ANNOUNCEMENT"]
    assert audit["processing"]["excluded_results_count"] == 1
    assert audit["mixed_content_extraction"].startswith("UNSUPPORTED")


def test_missing_catalyst_has_zero_contribution_without_weight_redistribution():
    channels = {name: DecisionChannel(name, 60, "VALID", 100, True)
                for name in HORIZON_WEIGHTS[SHORT_TERM]}
    baseline = _build_horizon_forecast(SHORT_TERM, channels)
    channels["CATALYST"] = DecisionChannel("CATALYST", None, "UNAVAILABLE", 0, False)
    missing = _build_horizon_forecast(SHORT_TERM, channels)
    assert "CATALYST" not in missing.contributions
    assert baseline.score == 60
    assert missing.score == 50 + (60 - 50) * (1 - HORIZON_WEIGHTS[SHORT_TERM]["CATALYST"])
    assert missing.confidence < baseline.confidence
    assert HORIZON_WEIGHTS[SHORT_TERM]["CATALYST"] == 0.07


def test_provider_failure_cannot_inflate_remaining_catalyst_weight():
    checked = UnifiedCatalystService(Provider()).analyze("BEL", history())
    failed = UnifiedCatalystService(Provider(fail=True)).analyze("BEL", history())
    assert (checked.score, checked.confidence) == (failed.score, failed.confidence)
    def forecast(result):
        channels = {name: DecisionChannel(name, 60, "VALID", 100, True)
                    for name in HORIZON_WEIGHTS[SHORT_TERM]}
        channels["CATALYST"] = DecisionChannel("CATALYST", result.score, result.state,
                                               result.confidence, result.available)
        return _build_horizon_forecast(SHORT_TERM, channels)
    assert forecast(checked).contributions == forecast(failed).contributions


def test_malformed_relationship_does_not_crash_or_score():
    result = aggregate(event(relationship={"supersedes_event_id": []}))
    assert not result.available
    assert result.metadata["discarded_events"][0]["reason"] == "MALFORMED_RELATIONSHIP"


def test_competing_corrections_quarantine_ambiguous_group():
    original = event("original")
    revisions = [replace(event(key, relationship={"supersedes_event_id": "original"}),
                         published_at=NOW) for key in ("a", "b")]
    assert not aggregate(original, *revisions).available


def test_results_only_and_announcements_only_are_valid_sources():
    assert UnifiedCatalystService().analyze("BEL", history()).available
    assert UnifiedCatalystService(Provider((raw(),))).analyze("BEL").available


def test_both_sources_empty_and_unusable_are_distinct():
    result = UnifiedCatalystService(Provider()).analyze("BEL", SimpleNamespace(quarterly=()))
    assert not result.available
    assert all(p["state"] == "CHECKED_NO_EVENTS" for p in result.metadata["provider_states"].values())
    malformed = aggregate(None)
    assert malformed.metadata["provider_states"]["NSE_ANNOUNCEMENT"]["state"] == "EVENTS_UNUSABLE"


@pytest.mark.parametrize('metadata', [
    {'event_value': {'amount': 100}}, {'event_value': [100]},
    {'event_value': '100'}, {'event_value': True}, {'event_value': -1},
    {'event_value': float('nan')}, {'event_value': float('inf')},
    {'symbol': []}, {'symbol': 123}, {'symbol': ''},
    {'relationship': {'economic_event_id': {}}},
    {'relationship': {'economic_event_id': 123}},
    {'relationship': {'revision_status': []}},
    {'relationship': {'supersedes_event_id': []}},
    {'relationship': {'cancels_event_id': {}}},
    {'relationship': {'supersedes_event_id': ''}},
])
@pytest.mark.parametrize('bad_first', [False, True])
def test_malformed_grouping_preserves_valid_batch(metadata, bad_first):
    a, c = event('a', event_value=100), event('c', event_value=200)
    bad = event('bad', **metadata)
    result = aggregate(*( (bad, a, c) if bad_first else (a, bad, c) ))
    baseline = aggregate(a, c)
    assert result.metadata['effective_event_ids'] == ['a', 'c']
    assert (result.score, result.confidence) == (baseline.score, baseline.confidence)
    rejection = result.metadata['discarded_events'][0]
    assert rejection['event_id'] == 'bad'
    assert rejection['source_channel'] == 'NSE_ANNOUNCEMENT'
    assert rejection['reason'] in {'MALFORMED_GROUPING_METADATA', 'MALFORMED_RELATIONSHIP'}


@pytest.mark.parametrize('identifier', [[], {}, 123, None, ''])
def test_malformed_event_identity_is_rejected(identifier):
    result = aggregate(event(identifier), event('valid'))
    assert result.metadata['effective_event_ids'] == ['valid']
    assert result.metadata['discarded_events'][0]['reason'] == 'MALFORMED_EVENT'
    assert result.metadata['discarded_events'][0]['source_channel'] == 'NSE_ANNOUNCEMENT'


def test_all_malformed_grouping_is_unavailable():
    result = aggregate(event('bad1', event_value={}), event('bad2', event_value=[]))
    assert not result.available
    assert result.metadata['effective_event_ids'] == []
    assert len(result.metadata['discarded_events']) == 2
    assert result.metadata['provider_states']['NSE_ANNOUNCEMENT']['state'] == 'EVENTS_UNUSABLE'


@pytest.mark.parametrize('value', [None, 0, 100, 100.5])
def test_valid_amounts_and_optional_relationship_identifiers(value):
    e = event('valid', event_value=value, relationship={
        'economic_event_id': 'contract-1', 'supersedes_event_id': None,
        'cancels_event_id': None, 'revision_status': None})
    result = aggregate(e)
    assert result.available
    assert result.metadata['effective_event_ids'] == ['valid']
    assert result.metadata['discarded_events'] == []


def test_none_optional_grouping_fields():
    result = aggregate(event('valid', symbol=None, event_value=None,
                             relationship={'economic_event_id': None}))
    assert result.available and result.metadata['discarded_events'] == []
