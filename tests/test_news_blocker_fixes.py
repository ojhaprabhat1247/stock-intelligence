"""Regression reproductions for the seven external-review blockers."""
from dataclasses import asdict, FrozenInstanceError, replace
from datetime import timedelta
from itertools import permutations
import json

import pytest

from app.news.models import DataOrigin
from app.news.providers import DevelopmentNewsProvider, NewsQuery
from app.news.service import NewsService, apply_news_overlay
from app.analysis.decision_engine import build_decision_engine_result
from test_news_intelligence import NOW, REGISTRY, analyze, claim, item, short, reasons


def response(key, target="event-1", **changes):
    return item(item_id=key, title=f"Response {key}", claims=(claim(
        economic_event_id=key, relationship="CORRECTS", target_event_id=target, **changes),))


@pytest.mark.parametrize("variants", [({}, {}), ({}, {"materiality": "SMALL"}),
    ({}, {"effect": "OPERATIONS_HALTED"}), ({}, {}, {})])
@pytest.mark.parametrize("verification", ["VERIFIED", "UNVERIFIED"])
def test_b1_competing_responses_never_double_vote(variants, verification):
    original = item(published_at=NOW-timedelta(hours=2), claims=(claim(verification=verification),))
    entries = [original] + [replace(response(f"c{i}", **v),
        published_at=NOW-timedelta(minutes=30*i)) for i, v in enumerate(variants)]
    for ordered in (entries, list(reversed(entries))):
        result = analyze(*ordered)
        assert result.metadata["effective_event_count"] == 0
        assert short(result)["score"] is None
        components = result.metadata["response_resolution"]["unresolved_components"]
        assert components and "COMPETING_RESPONSE_COMPONENT" in components[0]["reasons"]
        assert len(result.metadata["items"]) == len(entries)


@pytest.mark.parametrize("size", [1, 2, 3, 8])
def test_b1_entire_cycle_component_is_excluded(size):
    entries = [replace(response(str(i), str((i+1) % size)),
                       published_at=NOW-timedelta(minutes=i)) for i in range(size)]
    # Also block a response attached to a cyclic component.
    entries.append(response("dependent", "0"))
    for ordered in (entries, list(reversed(entries))):
        result = analyze(*ordered)
        assert result.metadata["effective_event_count"] == 0
        component = result.metadata["response_resolution"]["unresolved_components"][0]
        assert "CYCLIC_RESPONSE_COMPONENT" in component["reasons"]
        assert set(component["event_ids"]) == {str(i) for i in range(size)} | {"dependent"}


def test_b1_linear_chain_still_has_one_effective_fact():
    original = item(published_at=NOW-timedelta(hours=2))
    correction = replace(response("correction", effect="OPERATIONS_HALTED"),
                         published_at=NOW-timedelta(hours=1))
    final = response("final", "correction")
    result = analyze(original, correction, final)
    assert short(result)["score"] == 62.5
    assert short(result)["metadata"]["event_ids"] == ["final"]


@pytest.mark.parametrize("relationship", ["DENIES", "CORRECTS", "SUPERSEDES", "CONFIRMS"])
@pytest.mark.parametrize("lifecycle", ["RETRACTED", "SUPERSEDED", "CORRECTED"])
def test_b2_inactive_response_cannot_suppress_original(relationship, lifecycle):
    original = item(published_at=NOW-timedelta(hours=2), claims=(claim(effect="OPERATIONS_HALTED"),))
    inactive = response("inactive")
    inactive = replace(inactive, claims=(replace(inactive.claims[0], relationship=relationship,
                                                lifecycle=lifecycle),))
    result = analyze(original, inactive)
    assert result.horizons == analyze(original).horizons
    assert "INACTIVE_LIFECYCLE" in reasons(result)
    assert result.metadata["response_resolution"]["suppressed_event_ids"] == []


@pytest.mark.parametrize("lifecycle", ["RETRACTED", "SUPERSEDED"])
def test_b2_new_inactive_response_version_restores_original(lifecycle):
    original = item(published_at=NOW-timedelta(hours=2))
    active = replace(response("revision", effect="OPERATIONS_HALTED"), published_at=NOW-timedelta(hours=1))
    withdrawn = replace(active, updated_at=NOW, claims=(replace(active.claims[0], lifecycle=lifecycle),))
    assert short(analyze(original, active))["score"] < 50
    assert analyze(original, active, withdrawn).horizons == analyze(original).horizons


def test_b2_active_denial_neutralizes_without_opposite_alpha():
    original = item(published_at=NOW-timedelta(hours=1))
    denial = response("denial", effect="OPERATIONS_HALTED")
    denial = replace(denial, claims=(replace(denial.claims[0], relationship="DENIES"),))
    assert analyze(original, denial).metadata["effective_event_count"] == 0


def test_b2_prepublication_response_does_not_create_false_competition():
    original = item(published_at=NOW-timedelta(hours=1))
    too_early = replace(response("early"), published_at=NOW-timedelta(hours=2))
    valid = response("valid", effect="OPERATIONS_HALTED")
    result = analyze(original, too_early, valid)
    assert short(result)["score"] == 37.5
    assert short(result)["metadata"]["event_ids"] == ["valid"]


@pytest.mark.parametrize("unverified", [False, True])
def test_b1_fallback_cannot_rehabilitate_conflicting_verified_target(unverified):
    original = item(published_at=NOW-timedelta(hours=2))
    conflicting = replace(original, item_id="conflicting", claims=(claim(effect="OPERATIONS_HALTED"),))
    extra = [replace(original, item_id="unverified", claims=(claim(verification="UNVERIFIED"),))] if unverified else []
    result = analyze(original, conflicting, *extra, response("correction"))
    assert result.metadata["effective_event_count"] == 0


@pytest.mark.parametrize("bad_unicode", ["bad\ud800", "bad\udfff"])
@pytest.mark.parametrize("field", ["title", "summary", "provider_reference", "url", "provenance"])
def test_b3_unicode_isolated_at_item_boundary(bad_unicode, field):
    invalid = replace(item(item_id="bad"), **{field: bad_unicode})
    result = analyze(invalid, item())
    assert short(result)["score"] == 62.5
    assert "INVALID_UNICODE" in reasons(result)
    assert analyze(invalid).state == "MALFORMED_EVIDENCE"


@pytest.mark.parametrize("value", ["0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00"])
@pytest.mark.parametrize("field", ["published_at", "updated_at", "revision_at", "first_observed_at"])
def test_b3_utc_extremes_do_not_kill_sibling(value, field):
    invalid = replace(item(item_id="bad"), **{field: value})
    result = analyze(invalid, item())
    assert short(result)["score"] == 62.5
    assert "INVALID_TIMESTAMP" in reasons(result)
    assert analyze(invalid).state == "MALFORMED_EVIDENCE"


def test_b3_claim_reference_surrogate_is_rejected():
    assert "INVALID_UNICODE" in reasons(analyze(item(claims=(claim(official_reference="\ud800"),))))


@pytest.mark.parametrize("missing", ["independence_basis", "distinct_basis", "fact_basis", "materiality_basis"])
def test_b4_incomplete_copy_cannot_erase_supported_event(missing):
    base = item(item_id="z")
    copy = replace(base, item_id="a", claims=(replace(base.claims[0], **{missing: None}),))
    for entries in ((base, copy), (copy, base), (copy,)*20+(base,)):
        result = analyze(*entries)
        assert result.horizons == analyze(base).horizons
        assert result.metadata["effective_event_count"] == 1


def test_b4_no_manufactured_support_from_complementary_incomplete_copies():
    first = item(item_id="a", claims=(claim(independence_basis=None),))
    second = item(item_id="b", claims=(claim(distinct_basis=None),))
    assert analyze(first, second).metadata["effective_event_count"] == 0


@pytest.mark.parametrize("field", ["independence_basis", "identity_basis", "fact_basis", "official_reference"])
def test_b4_conflicting_provenance_fails_conservatively(field):
    original = item(claims=(replace(claim(), **{field: "reference A"}),))
    conflict = replace(original, item_id="conflict", claims=(replace(original.claims[0], **{field: "reference B"}),))
    for ordered in ((original, conflict), (conflict, original)):
        result = analyze(*ordered)
        assert result.metadata["effective_event_count"] == 0
        assert "CONFLICTING_EVENT_PROVENANCE" in reasons(result)


def test_b4_complete_serialized_result_is_permutation_invariant():
    base = item(item_id="z")
    a = replace(base, item_id="a", claims=(claim(independence_basis=None),))
    b = replace(base, item_id="b", claims=(claim(distinct_basis=None),))
    outputs = {json.dumps(analyze(*ordered).as_decision_evidence(), sort_keys=True)
               for ordered in permutations((base, a, b))}
    assert len(outputs) == 1


def test_b4_provider_order_does_not_change_supported_cluster():
    from test_news_intelligence import batch, analyze_news
    from app.news.models import NewsBatch
    base = item(item_id="z")
    copy = replace(base, provider_id="other", item_id="a", claims=(claim(independence_basis=None),))
    batches = (batch(base), NewsBatch("other", (copy,), "VALID_EVIDENCE", batch(base).retrieval))
    first = analyze_news(batches,symbol="BEL",registry=REGISTRY,evaluation_time=NOW)
    last = analyze_news(tuple(reversed(batches)),symbol="BEL",registry=REGISTRY,evaluation_time=NOW)
    assert first.as_decision_evidence() == last.as_decision_evidence()
    assert first.horizons == analyze(base).horizons


@pytest.mark.parametrize("future_count", [199, 200, 300])
@pytest.mark.parametrize("mode", ["LIVE", "HISTORICAL_REPLAY"])
def test_b5_future_records_do_not_consume_eligible_capacity(future_count, mode):
    future = item(item_id="future", published_at=NOW+timedelta(hours=1))
    def run(entries):
        return NewsService((DevelopmentNewsProvider(entries, coverage_known=True),), REGISTRY).analyze(
            "BEL", evaluation_time=NOW, mode=mode)
    baseline = run((item(),))
    first = run((item(),)+(future,)*future_count)
    last = run((future,)*future_count+(item(),))
    assert baseline.horizons == first.horizons == last.horizons
    assert first.as_decision_evidence() == last.as_decision_evidence()
    assert first.metadata["providers"][0]["admitted_count"] == 1
    assert first.metadata["providers"][0]["time_or_malformed_exclusion_count"] == future_count


def test_b5_engine_and_provider_share_admission_policy():
    from test_news_intelligence import batch, analyze_news
    entries = (item(item_id="future", published_at=NOW+timedelta(hours=1)),)*200+(item(),)
    direct = analyze_news((batch(*entries),),symbol="BEL",registry=REGISTRY,evaluation_time=NOW)
    via_provider = NewsService((DevelopmentNewsProvider(entries,coverage_known=True),), REGISTRY).analyze("BEL",evaluation_time=NOW)
    assert direct.horizons == via_provider.horizons


@pytest.mark.parametrize("mode", ["LIVE", "HISTORICAL_REPLAY"])
def test_b5_over_200_eligible_is_deterministic_and_bounded(mode):
    entries = tuple(item(item_id=f"{i:03}", title=f"Fact {i}", claims=(claim(economic_event_id=str(i)),)) for i in range(205))
    def run(rows):
        return NewsService((DevelopmentNewsProvider(rows,coverage_known=True),),REGISTRY).analyze("BEL",evaluation_time=NOW,mode=mode)
    first, reverse = run(entries), run(tuple(reversed(entries)))
    assert first.as_decision_evidence() == reverse.as_decision_evidence()
    assert len(first.metadata["items"]) == 200
    audit = first.metadata["providers"][0]
    assert audit["eligible_count"] == 205 and audit["admitted_count"] == 200
    assert audit["retrieval"]["truncated"] and short(first)["confidence"] == 50


def test_b5_repeated_delivery_does_not_consume_capacity_or_confidence():
    assert analyze(*([item()]*300)).horizons == analyze(item()).horizons


def test_b5_admission_cannot_resurrect_old_article_version():
    versions = tuple(item(item_id="a", published_at=NOW-timedelta(days=1),
        updated_at=NOW-timedelta(minutes=201-i), claims=(claim(effect="OPERATIONS_RESUMED"),)) for i in range(201))
    latest = replace(versions[-1],updated_at=NOW,claims=(claim(effect="OPERATIONS_HALTED"),))
    result = analyze(*versions, latest)
    assert short(result)["score"] < 50
    assert result.metadata["providers"][0]["admitted_count"] == 1


def test_b5_candidate_limit_is_not_removed():
    with pytest.raises(ValueError):
        DevelopmentNewsProvider((item(),)*1001)
    result = analyze(*([item()]*1001))
    assert result.state == "MALFORMED_EVIDENCE"
    assert not short(result)["available"]


@pytest.mark.parametrize("bad_id", [None, "", "   ", {}, []])
def test_b6_invalid_claim_id_never_gets_a_placeholder(bad_id):
    result = analyze(item(item_id="bad", claims=(claim(claim_id=bad_id),)), item())
    assert short(result)["score"] == 62.5
    assert "placeholder" not in json.dumps(result.as_decision_evidence())


def test_b6_missing_claim_id_is_rejected_and_valid_id_preserved():
    payload = asdict(claim())
    del payload["claim_id"]
    result = analyze(item(item_id="bad", claims=(payload,)), item())
    assert short(result)["score"] == 62.5
    assert "CLAIM_ID_MISSING" in reasons(result)
    assert result.metadata["event_contributions"][0]["claim_id"] == "claim-1"


@pytest.mark.parametrize("coverage_known", [False, True])
def test_b7_custom_label_cannot_hide_origin(coverage_known):
    news = replace(item(), provider_id="feed", provenance=None)
    provider = DevelopmentNewsProvider((news,),provider_id="feed",coverage_known=coverage_known)
    with pytest.raises(AttributeError):
        provider.origin = DataOrigin.PRODUCTION
    batch = provider.fetch(NewsQuery("BEL", NOW, "LIVE"))
    assert batch.origin is DataOrigin.DEVELOPMENT_SYNTHETIC
    with pytest.raises(FrozenInstanceError):
        batch.origin = DataOrigin.PRODUCTION
    result = NewsService((provider,),REGISTRY).analyze("BEL",evaluation_time=NOW,mode="LIVE")
    serialized = result.as_decision_evidence()
    assert serialized["data_origins"] == ["DEVELOPMENT_SYNTHETIC"]
    assert serialized["production_suitable"] is False
    assert result.metadata["providers"][0]["origin"] == "DEVELOPMENT_SYNTHETIC"
    assert short(result)["confidence"] == (100 if coverage_known else 50)
    with pytest.raises(FrozenInstanceError):
        result.origins = (DataOrigin.PRODUCTION,)
    result.metadata["data_origins"] = ["PRODUCTION"]
    result.metadata["production_suitable"] = True
    assert result.as_decision_evidence()["metadata"]["data_origins"] == ["DEVELOPMENT_SYNTHETIC"]
    assert result.as_decision_evidence()["production_suitable"] is False


def test_b7_loader_preserves_typed_origin(tmp_path):
    path = tmp_path / "fixture.json"
    path.write_text(json.dumps({"validation_kind":"SYNTHETIC_DEVELOPMENT_ONLY", "items":[]}))
    provider = DevelopmentNewsProvider.from_json(path)
    assert provider.fetch(NewsQuery("BEL",NOW,"LIVE")).origin is DataOrigin.DEVELOPMENT_SYNTHETIC


def test_b7_scanner_and_decision_audit_propagate_origin():
    service = NewsService((DevelopmentNewsProvider((item(),),coverage_known=True),),REGISTRY)
    scan = apply_news_overlay({"qualified":[{"symbol":"BEL"}]},service,evaluation_time=NOW)
    record = scan["qualified"][0]
    assert record["news_analysis"]["production_suitable"] is False
    result = build_decision_engine_result(record,news_evidence=record["news_evidence"])
    assert result["channels"]["NEWS"]["metadata"]["data_origins"] == ["DEVELOPMENT_SYNTHETIC"]
    assert result["channels"]["NEWS"]["metadata"]["production_suitable"] is False


@pytest.mark.parametrize("count", [4, 5])
def test_four_and_five_event_saturation_boundaries(count):
    result = analyze(*(item(item_id=str(i),title=f"Event {i}",claims=(claim(economic_event_id=str(i)),)) for i in range(count)))
    assert result.metadata["effective_event_count"] == count
    assert short(result)["score"] == 100
