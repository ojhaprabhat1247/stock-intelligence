from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from itertools import permutations

import pytest

from app.news.engine import analyze_news
from app.news.identity import IdentityRegistry
from app.news.models import (AffectedEntity, CatalystCoverage, CatalystFact, NewsBatch,
    NewsClaim, NewsItem, RetrievalAudit, SecurityIdentity)
from app.news.normalizer import content_digest, normalize_item
from app.news.providers import DevelopmentNewsProvider, NewsProviderError
from app.news.service import NewsService

NOW = datetime(2026, 9, 19, 10, tzinfo=timezone.utc)
IDENTITY = SecurityIdentity("NSE", "DEV:BEL", "BEL", "DEV:COMPANY:BEL", "synthetic test registry",
                            ("Bharat Test Limited",), ("BEL",))
REGISTRY = IdentityRegistry((IDENTITY,))
ENTITY = AffectedEntity(company_id=IDENTITY.company_id, role="DIRECT", provenance="fixture identity")


def claim(**kwargs):
    defaults = dict(claim_id="claim-1", economic_event_id="event-1", identity_basis="primary reference 1",
        independence_basis="separate structured primary fact", category="OPERATIONAL_DISRUPTION",
        effect="OPERATIONS_RESUMED", fact_basis="primary operations notice",
        materiality="HIGH", materiality_basis="explicit fixture whole-facility scope",
        verification="VERIFIED", verification_basis="primary statement",
        verification_source_class="PRIMARY", distinct_basis="separate operational fact",
        horizons=("SHORT_TERM",), entities=(ENTITY,), structured=True)
    return NewsClaim(**{**defaults, **kwargs})


def item(**kwargs):
    defaults = dict(item_id="article-1", provider_id="development", publisher="Synthetic Publisher",
        title="Synthetic operations notice", published_at=NOW, first_observed_at=NOW,
        timestamp_basis="FIXTURE_EXACT", timestamp_trusted=True, historical_version_available=True,
        provenance="SYNTHETIC_TEST_ONLY", claims=(claim(),))
    return NewsItem(**{**defaults, **kwargs})


def batch(*items, **kwargs):
    return NewsBatch("development", items, "VALID_EVIDENCE" if items else "CHECKED_EMPTY",
        RetrievalAudit("BEL", pages_requested=1, pages_completed=1,
                       pagination_complete=True, provider_coverage="KNOWN", **kwargs))


def analyze(*items, **kwargs):
    return analyze_news((batch(*items),), symbol="BEL", registry=REGISTRY,
                        evaluation_time=kwargs.pop("evaluation_time", NOW), **kwargs)


def short(result):
    return result.horizons["SHORT_TERM"]


def reasons(result):
    return result.metadata["exclusion_counts"]


def projection(result):
    return result.horizons


def test_verified_positive_negative_and_neutral_are_evidence():
    assert short(analyze(item()))["score"] == 62.5
    assert short(analyze(item(claims=(claim(effect="OPERATIONS_HALTED"),))))["score"] == 37.5
    neutral = analyze(item(claims=(claim(category="OTHER", effect="VERIFIED_NO_ECONOMIC_CHANGE"),)))
    assert short(neutral)["score"] == 50 and short(neutral)["available"]


@pytest.mark.parametrize("category", ["RESULTS", "ORDER_CONTRACT", "CAPACITY_CAPEX", "LEGAL", "UNKNOWN"])
def test_represented_does_not_mean_directionally_scorable(category):
    result = analyze(item(claims=(claim(category=category),)))
    assert not short(result)["available"]
    assert "UNSUPPORTED_INTERPRETATION" in reasons(result)


def test_checked_empty_and_failure_are_distinct_from_neutral():
    assert analyze().state == "CHECKED_EMPTY"
    result = analyze_news((), symbol="BEL", registry=REGISTRY, evaluation_time=NOW)
    assert result.state == "PROVIDER_UNAVAILABLE"
    assert short(result)["score"] is None


@pytest.mark.parametrize("offset,eligible", [(-1, True), (0, True), (1, False)])
def test_exact_publication_boundary(offset, eligible):
    news = item(published_at=NOW + timedelta(seconds=offset))
    assert short(analyze(news))["available"] is eligible


def test_future_old_event_story_does_not_leak():
    future = item(published_at=NOW + timedelta(hours=1), summary="Describes an event last year")
    assert projection(analyze(item(), future)) == projection(analyze(item()))


@pytest.mark.parametrize("changes", [{"published_at": None}, {"timestamp_trusted": False},
                                     {"timestamp_basis": "UNKNOWN"}, {"published_at": datetime(2026, 1, 1)}])
def test_unknown_or_naive_time_fails_closed(changes):
    assert not short(analyze(item(**changes)))["available"]


def test_revised_current_body_cannot_leak_to_original_publication():
    original = item(published_at=NOW - timedelta(hours=1))
    revision = replace(original, updated_at=NOW + timedelta(hours=1),
                       summary="later correction", claims=(claim(effect="OPERATIONS_HALTED"),))
    assert not short(analyze(revision, mode="HISTORICAL_REPLAY"))["available"]
    assert projection(analyze(original, revision, mode="HISTORICAL_REPLAY")) == projection(
        analyze(original, mode="HISTORICAL_REPLAY"))
    later = analyze(original, revision, mode="HISTORICAL_REPLAY", evaluation_time=NOW + timedelta(hours=2))
    assert short(later)["score"] < 50
    assert "SUPERSEDED_VERSION" in reasons(later)


def test_historical_archive_required_and_hash_checked():
    result = analyze(item(historical_version_available=False), mode="HISTORICAL_REPLAY")
    assert "HISTORICAL_VERSION_UNAVAILABLE" in reasons(result)
    assert "CONTENT_HASH_MISMATCH" in reasons(analyze(item(content_hash="f" * 64)))
    i = item()
    assert short(analyze(replace(i, content_hash=content_digest(i))))["available"]


def test_public_information_and_system_observation_are_separate():
    late = item(first_observed_at=NOW + timedelta(hours=2))
    assert short(analyze(late, mode="HISTORICAL_REPLAY"))["available"]
    assert not short(analyze(late, mode="HISTORICAL_REPLAY", boundary="SYSTEM_OBSERVATION_TIME"))["available"]
    assert not short(analyze(late, mode="LIVE"))["available"]
    with pytest.raises(ValueError):
        analyze(late, mode="LIVE", boundary="PUBLIC_INFORMATION_TIME")


def test_stale_event_and_category_specific_lifetime():
    old = item(published_at=NOW - timedelta(days=31))
    assert analyze(old).state == "ONLY_STALE"
    credit = replace(old, claims=(claim(category="RATING_CREDIT", effect="CREDIT_UPGRADE"),))
    assert short(analyze(credit))["available"]


@pytest.mark.parametrize("entity", [
    AffectedEntity(alias="BEL", role="DIRECT", provenance="ambiguous alias"),
    AffectedEntity(alias="Bharat", role="DIRECT", provenance="substring"),
    AffectedEntity(company_id="unrelated", role="DIRECT", provenance="wrong company"),
    AffectedEntity(company_id="subsidiary", role="SUBSIDIARY", provenance="subsidiary mention"),
    AffectedEntity(company_id=IDENTITY.company_id, symbol="OTHER", exchange="NSE", role="DIRECT", provenance="conflict"),
])
def test_entity_ambiguity_unrelated_and_subsidiary_fail_closed(entity):
    result = analyze(item(claims=(claim(entities=(entity,)),)))
    assert not short(result)["available"]
    assert result.metadata["items"][0]["visible_for_discovery_and_audit"]


def test_exact_alias_security_and_explicit_parent_relevance():
    for entity in (
        AffectedEntity(alias="Bharat Test Limited", role="DIRECT", provenance="registry"),
        AffectedEntity(exchange="NSE", security_id="DEV:BEL", role="DIRECT", provenance="security master"),
        AffectedEntity(company_id="subsidiary", role="SUBSIDIARY", provenance="registry",
                       related_company_id=IDENTITY.company_id, relationship_basis="owned entity",
                       relevance_basis="documented effect on parent"),
    ):
        assert short(analyze(item(claims=(claim(entities=(entity,)),))))["available"]


def test_multi_company_roles_do_not_propagate_by_title():
    other = AffectedEntity(company_id="other", role="CUSTOMER", provenance="structured customer")
    assert short(analyze(item(claims=(claim(entities=(other, ENTITY)),))))["available"]
    assert not short(analyze(item(title="BEL is mentioned", claims=(claim(entities=(other,)),))))["available"]


def test_twenty_copies_and_repeated_ingestion_do_not_amplify():
    original = item()
    copies = [replace(original, item_id=f"copy-{n}", publisher=f"Syndicator {n}") for n in range(20)]
    assert projection(analyze(*copies)) == projection(analyze(original))
    assert projection(analyze(original, original)) == projection(analyze(original))
    assert analyze(*copies).metadata["effective_event_count"] == 1


def test_same_economic_event_different_wording_stays_one_event():
    copies = [item(item_id="a"), item(item_id="b", title="Completely rewritten description")]
    assert analyze(*copies).metadata["effective_event_count"] == 1


def test_independent_events_contribute_and_permutation_is_invariant():
    a = item()
    b = item(item_id="b", title="Separate incident", claims=(claim(economic_event_id="event-2"),))
    c = item(item_id="c", title="Third incident", claims=(claim(economic_event_id="event-3", effect="OPERATIONS_HALTED"),))
    baseline = projection(analyze(a, b, c))
    assert short(analyze(a, b))["score"] == 75
    for perm in permutations((a, b, c)):
        assert projection(analyze(*perm)) == baseline


def test_conflicting_same_event_fails_closed_without_majority_vote():
    a = item()
    b = item(item_id="b", claims=(claim(effect="OPERATIONS_HALTED"),))
    assert not short(analyze(a, b, a))["available"]
    assert "CONTRADICTORY_EVENT" in reasons(analyze(a, b))


def test_unknown_independence_and_unstructured_article_retained():
    for c in (claim(independence_basis=None), claim(structured=False), claim(economic_event_id=None)):
        result = analyze(item(claims=(c,)))
        assert not short(result)["available"]
        assert result.metadata["items"][0]["visible_for_discovery_and_audit"]


def test_catalyst_overlap_and_no_match_are_not_distinct():
    fact = CatalystFact("event-1", IDENTITY.company_id, NOW, NOW, historical_version_available=True)
    covered = CatalystCoverage((fact,), True, NOW, True)
    assert analyze(item(), catalyst_coverage=covered).state == "ONLY_CATALYST_OVERLAP"
    uncertain = item(claims=(claim(distinct_basis=None, category="ORDER_CONTRACT"),))
    assert "CHECK_UNAVAILABLE" in reasons(analyze(uncertain))
    assert "POSSIBLE_OVERLAP" in reasons(analyze(uncertain,
        catalyst_coverage=CatalystCoverage((), True, NOW, True)))


def test_late_official_overlap_is_point_in_time_safe():
    fact = CatalystFact("event-1", IDENTITY.company_id, NOW + timedelta(hours=1),
                        NOW + timedelta(hours=2), historical_version_available=True)
    coverage = CatalystCoverage((fact,))
    assert short(analyze(item(), catalyst_coverage=coverage, mode="HISTORICAL_REPLAY"))["available"]
    assert not short(analyze(item(), catalyst_coverage=coverage, mode="HISTORICAL_REPLAY",
                            evaluation_time=NOW + timedelta(hours=1)))["available"]
    assert short(analyze(item(), catalyst_coverage=coverage, mode="HISTORICAL_REPLAY",
        boundary="SYSTEM_OBSERVATION_TIME", evaluation_time=NOW + timedelta(hours=1)))["available"]


def test_duplicate_claim_and_structured_distinct_claim_in_one_article():
    overlap = CatalystCoverage((CatalystFact("duplicate", IDENTITY.company_id, NOW, NOW),))
    duplicate = claim(claim_id="order", economic_event_id="duplicate", category="ORDER_CONTRACT")
    result = analyze(item(claims=(duplicate, claim())), catalyst_coverage=overlap)
    assert short(result)["score"] == 62.5
    assert "CONFIRMED_OVERLAP" in reasons(result)
    assert result.metadata["effective_event_count"] == 1


@pytest.mark.parametrize("verification", ["UNVERIFIED", "DISPUTED"])
def test_publisher_reputation_does_not_verify_claim(verification):
    r = analyze(item(source_class="ESTABLISHED", claims=(claim(verification=verification),)))
    assert not short(r)["available"] and r.state == "ONLY_UNVERIFIED"


@pytest.mark.parametrize("original_verified", [True, False])
def test_denial_neutralizes_without_inventing_opposite_vote(original_verified):
    original = item(published_at=NOW - timedelta(hours=1),
                    claims=(claim(verification="VERIFIED" if original_verified else "UNVERIFIED"),))
    denial = item(item_id="denial", title="Verified denial", claims=(claim(
        economic_event_id="denial", relationship="DENIES", target_event_id="event-1",
        effect="OPERATIONS_HALTED"),))
    result = analyze(original, denial)
    assert not short(result)["available"]
    assert "DENIAL_NO_OPPOSITE_VOTE" in reasons(result)
    assert len(result.metadata["items"]) == 2


def test_correction_supersession_chain_and_future_record_invariance():
    original = item(published_at=NOW - timedelta(hours=2))
    correction = item(item_id="b", title="correction", published_at=NOW - timedelta(hours=1),
        claims=(claim(economic_event_id="b", relationship="CORRECTS", target_event_id="event-1",
                      effect="OPERATIONS_HALTED"),))
    final = item(item_id="c", title="superseding report", claims=(claim(
        economic_event_id="c", relationship="SUPERSEDES", target_event_id="b"),))
    assert short(analyze(original, correction))["score"] < 50
    assert short(analyze(original, correction, final))["score"] == 62.5
    assert projection(analyze(original, correction, final, evaluation_time=NOW - timedelta(hours=1))) == projection(
        analyze(original, correction, evaluation_time=NOW - timedelta(hours=1)))


@pytest.mark.parametrize("bad", [None, [], {"item_id": {}}, {"provider_id": []},
    asdict(item(published_at="not a date")), asdict(item(url="http://evil.example")),
    asdict(item(url="https://user:secret@example.com")),
    asdict(item(claims=(claim(economic_event_id=[]),))),
    asdict(item(claims=(claim(materiality=float("nan")),))),
    asdict(item(claims=(claim(horizons=({},)),))),
    asdict(item(claims=(claim(entities=({},)),))),
])
def test_malformed_sibling_never_kills_good_record(bad):
    result = analyze(bad, item())
    assert short(result)["score"] == 62.5
    assert len(result.metadata["items"]) == 2


def test_sensitive_metadata_and_url_query_not_exposed():
    n = normalize_item(item(url="https://example.com/story?token=secret#secret",
                            raw_metadata={"Authorization": "secret", "language": "en"}), "development")
    assert n.url == "https://example.com/story"
    assert n.raw_metadata == {"language": "en"}


def test_partial_pagination_and_provider_failure_reduce_confidence_not_direction():
    partial = NewsBatch("development", (item(),), "VALID_EVIDENCE", RetrievalAudit("BEL",
        pages_requested=4, pages_completed=2, truncated=True, partial_failure=True))
    good = analyze(item())
    result = analyze_news((partial, NewsBatch("failed", state="PROVIDER_UNAVAILABLE")),
                         symbol="BEL", registry=REGISTRY, evaluation_time=NOW)
    assert short(result)["score"] == short(good)["score"]
    assert short(result)["confidence"] == 50 < short(good)["confidence"]
    assert not result.metadata["retrieval_complete"]
    assert len(result.metadata["providers"]) == 2


def test_sentiment_filtered_retrieval_cannot_score():
    result = analyze_news((batch(item(), sentiment_filtered=True),), symbol="BEL", registry=REGISTRY, evaluation_time=NOW)
    assert not short(result)["available"]


def test_source_trust_affects_confidence_only():
    a = analyze(item())
    b = analyze(item(claims=(claim(verification_source_class="SECONDARY"),)))
    assert short(a)["score"] == short(b)["score"]
    assert short(b)["confidence"] == 50


def test_score_caps_are_bounded():
    entries = [item(item_id=str(n), title=f"Independent fact {n}",
                    claims=(claim(economic_event_id=str(n)),)) for n in range(20)]
    assert short(analyze(*entries))["score"] == 100
    assert short(analyze(*[replace(i, claims=(replace(i.claims[0], effect="OPERATIONS_HALTED"),))
                           for i in entries]))["score"] == 0


def test_provider_exception_sanitized_and_other_provider_survives():
    class Failed:
        provider_id = "failed"
        historical_supported = True
        def fetch(self, query):
            raise NewsProviderError("Authorization: secret")
    service = NewsService((Failed(), DevelopmentNewsProvider((item(),))), REGISTRY)
    result = service.analyze("BEL", evaluation_time=NOW)
    assert short(result)["available"]
    assert "secret" not in repr(result)


def test_historical_mode_never_calls_live_only_provider():
    class LiveOnly:
        provider_id = "live-only"
        historical_supported = False
        def fetch(self, query):
            raise AssertionError("live endpoint must not be called")
    result = NewsService((LiveOnly(),), REGISTRY).analyze("BEL", mode="HISTORICAL_REPLAY", evaluation_time=NOW)
    assert result.state == "PROVIDER_UNAVAILABLE"


def test_provider_item_limit_is_audited():
    provider = DevelopmentNewsProvider(tuple(item(item_id=str(n)) for n in range(201)))
    result = NewsService((provider,), REGISTRY).analyze("BEL", evaluation_time=NOW)
    assert len(result.metadata["items"]) == 200
    assert result.metadata["providers"][0]["retrieval"]["truncated"]


@pytest.mark.parametrize("field", ["item_id", "provider_id", "publisher", "title", "summary",
    "source_class", "timestamp_basis", "content_hash", "provenance", "story_id", "url"])
@pytest.mark.parametrize("value", [{}, [], float("inf")])
def test_scalar_item_fields_reject_containers_and_nonfinite(field, value):
    result = analyze(replace(item(), **{field: value}), item())
    assert short(result)["score"] == 62.5


@pytest.mark.parametrize("field", ["claim_id", "economic_event_id", "category", "verification",
    "lifecycle", "relationship", "target_event_id", "materiality", "verification_source_class"])
@pytest.mark.parametrize("value", [{}, [], float("nan")])
def test_claim_fields_validated_before_hashing(field, value):
    malformed = item(claims=(replace(claim(), **{field: value}),))
    assert short(analyze(malformed, item()))["score"] == 62.5


def test_normalized_headline_story_audit_is_separate_from_event_dedupe():
    a, b = item(item_id="a", title="Operations RESUMED!"), item(item_id="b", title="operations resumed")
    result = analyze(a, b)
    assert result.metadata["effective_event_count"] == 1
    assert len(result.metadata["story_clusters"]) == 1
    assert all(r["story_duplicate"] for r in result.metadata["items"])


def test_distinct_same_category_claims_preserved_in_one_article():
    first = claim(claim_id="a", economic_event_id="a", fact_basis="facility A notice")
    second = claim(claim_id="b", economic_event_id="b", fact_basis="facility B notice")
    assert analyze(item(claims=(first, second))).metadata["effective_event_count"] == 2


def test_bad_coverage_collection_cannot_crash():
    assert short(analyze(item(), catalyst_coverage=CatalystCoverage(facts=None)))["available"]


def test_fixture_file_requires_label_and_has_hard_byte_limit(tmp_path):
    path = tmp_path / "fixture.json"
    path.write_text('{"items": []}')
    with pytest.raises(ValueError):
        DevelopmentNewsProvider.from_json(path)
    path.write_text('{"validation_kind":"SYNTHETIC_DEVELOPMENT_ONLY","items":[]}')
    assert DevelopmentNewsProvider.from_json(path).items == ()
    path.write_bytes(b" " * (2 * 1024 * 1024 + 1))
    with pytest.raises(ValueError, match="2 MiB"):
        DevelopmentNewsProvider.from_json(path)


def test_retracted_and_superseded_items_are_audited_without_direction():
    for lifecycle in ("RETRACTED", "SUPERSEDED", "CORRECTED"):
        result = analyze(item(claims=(claim(lifecycle=lifecycle),)))
        assert not short(result)["available"]
        assert "INACTIVE_LIFECYCLE" in reasons(result)
