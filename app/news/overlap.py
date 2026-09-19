"""Coverage-aware Catalyst bridge. Absence of a match never proves novelty."""
from app.news.models import CatalystCoverage, CatalystFact, Overlap
from app.news.normalizer import utc


def from_catalyst_evidence(evidence, identity):
    if not isinstance(evidence, dict) or identity is None:
        return CatalystCoverage()
    meta = evidence.get("metadata")
    if not isinstance(meta, dict):
        return CatalystCoverage()
    facts = []
    # Unified Catalyst's input audit is not guaranteed usable; accept only
    # events surviving its validation/relationship processing.
    ids = meta.get("effective_event_ids", [])
    if not isinstance(ids, (list, tuple)):
        return CatalystCoverage()
    ids = {i for i in ids if isinstance(i, str)}
    events = meta.get("input_events", [])
    if not isinstance(events, (list, tuple)):
        return CatalystCoverage()
    for event in events[:800]:
        if not isinstance(event, dict) or not isinstance(event.get("event_id"), str):
            continue
        m = event.get("metadata")
        if not isinstance(m, dict) or event["event_id"] not in ids or m.get("symbol") != identity.symbol:
            continue
        published = utc(event.get("published_at"))
        if published is None or m.get("publication_time_verified", True) is not True:
            continue
        relation = m.get("relationship", {})
        economic_id = relation.get("economic_event_id") if isinstance(relation, dict) else None
        reference = m.get("exchange_reference")
        facts.append(CatalystFact(
            economic_id if isinstance(economic_id, str) and economic_id else event["event_id"],
            identity.company_id, published, utc(m.get("first_seen_at") or m.get("observed_at")),
            reference if isinstance(reference, str) else None,
            m.get("historical_replay_supported") is True))
    # Accepted Catalyst does not certify complete retrieval/market coverage.
    return CatalystCoverage(tuple(facts), False, utc(meta.get("as_of")), False)


def assess(claim, coverage, company_id, cutoff, historical, system_time):
    facts = coverage.facts if isinstance(coverage.facts, (tuple, list)) else ()
    for fact in facts[:800]:
        if not isinstance(fact, CatalystFact):
            continue
        published, observed = utc(fact.published_at), utc(fact.first_observed_at)
        # Current live Catalyst evidence is already present in this evaluation.
        # Use its evaluation boundary only for live overlap suppression; never
        # relabel it as an article's first-observed time or a historical snapshot.
        checked = utc(coverage.checked_at)
        present_live = not historical and checked is not None and checked <= cutoff
        if (published is None or published > cutoff or fact.company_id != company_id
                or historical and fact.historical_version_available is not True
                or system_time and ((observed is None and not present_live)
                                    or observed is not None and observed > cutoff)):
            continue
        if (claim.economic_event_id == fact.economic_event_id or
                claim.official_reference and claim.official_reference == fact.official_reference):
            return Overlap.CONFIRMED_OVERLAP.value
    if claim.distinct_basis and claim.structured and claim.identity_basis:
        return Overlap.DISTINCT_SUPPORTED.value
    checked = utc(coverage.checked_at)
    complete = (coverage.complete is True and checked is not None and checked <= cutoff
                and (not historical or coverage.historical_version_available is True))
    return (Overlap.POSSIBLE_OVERLAP if complete else Overlap.CHECK_UNAVAILABLE).value
