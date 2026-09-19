"""Pure News pipeline; all effective evidence remains linked to discovery audit."""
from collections import Counter
from dataclasses import asdict
from datetime import datetime
import json
from math import fsum

from app.news.models import (CatalystCoverage, DataOrigin, EvaluationMode, HORIZONS, NewsBatch,
                             NewsResult, RetrievalAudit, TimeBoundary)
from app.news.normalizer import InvalidNews, headline_key, normalize_item, text, utc
from app.news.overlap import assess
from app.news.policy import CATEGORY_SUPPORT, POLICY_VERSION, TRUST_CAP, interpretation
from app.news.providers import MAX_CANDIDATES
from app.news.responses import resolve_responses

MAX_PROVIDERS = 4
MAX_ITEMS_PER_PROVIDER = 200


def _json(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _json(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json(v) for v in value]
    return value


def _time_reason(item, cutoff, historical, system_time):
    if not item.timestamp_trusted or item.timestamp_basis == "UNKNOWN" or item.published_at is None:
        return "PUBLICATION_TIME_UNTRUSTED"
    if any(t > cutoff for t in (item.published_at, item.updated_at, item.revision_at) if t):
        return "NOT_AVAILABLE_AS_OF"
    if any(t < item.published_at for t in (item.updated_at, item.revision_at) if t):
        return "INVALID_VERSION_TIME"
    if system_time and (item.first_observed_at is None or item.first_observed_at > cutoff):
        return "NOT_OBSERVED_AS_OF"
    if historical and not item.historical_version_available:
        return "HISTORICAL_VERSION_UNAVAILABLE"
    return None


def _retrieval_valid(audit):
    return (isinstance(audit, RetrievalAudit)
            and isinstance(audit.query, str) and len(audit.query) <= 512
            and audit.filter == "SECURITY_ONLY"
            and audit.provider_coverage in ("KNOWN", "UNKNOWN")
            and all(type(v) is int and 0 <= v <= 4 for v in
                    (audit.pages_requested, audit.pages_completed))
            and audit.pages_completed <= audit.pages_requested
            and all(type(v) is bool for v in (audit.pagination_complete, audit.truncated,
                                             audit.partial_failure, audit.sentiment_filtered)))


def _version_time(item):
    return max(t for t in (item.published_at, item.updated_at, item.revision_at) if t)


def analyze_news(batches, *, symbol, registry, evaluation_time,
                 mode=EvaluationMode.LIVE, boundary=None, catalyst_coverage=None):
    cutoff = utc(evaluation_time)
    if cutoff is None:
        raise ValueError("evaluation_time must be timezone-aware")
    mode = EvaluationMode(mode)
    boundary = TimeBoundary(boundary or (TimeBoundary.SYSTEM_OBSERVATION_TIME
        if mode == EvaluationMode.LIVE else TimeBoundary.PUBLIC_INFORMATION_TIME))
    if mode == EvaluationMode.LIVE and boundary != TimeBoundary.SYSTEM_OBSERVATION_TIME:
        raise ValueError("LIVE requires SYSTEM_OBSERVATION_TIME")
    historical = mode == EvaluationMode.HISTORICAL_REPLAY
    system_time = boundary == TimeBoundary.SYSTEM_OBSERVATION_TIME
    text(symbol, required=True, limit=128)
    if not isinstance(batches, (tuple, list)) or len(batches) > MAX_PROVIDERS:
        raise ValueError("at most four provider batches per evaluation")
    coverage = catalyst_coverage if isinstance(catalyst_coverage, CatalystCoverage) else CatalystCoverage()
    identity = registry.identities.get(symbol.upper())
    audit, providers, candidates = [], [], []
    for batch in batches:
        if (not isinstance(batch, NewsBatch) or not isinstance(batch.provider_id, str)
                or not batch.provider_id or len(batch.provider_id) > 128 or not _retrieval_valid(batch.retrieval)
                or not isinstance(batch.items, (tuple, list))
                or len(batch.items) > MAX_CANDIDATES
                or batch.state not in ("VALID_EVIDENCE", "CHECKED_EMPTY", "PROVIDER_UNAVAILABLE")):
            providers.append({"state": "MALFORMED_EVIDENCE", "complete": False})
            continue
        retrieval = batch.retrieval
        complete = (retrieval.pagination_complete and not retrieval.truncated
                    and not retrieval.partial_failure and not retrieval.sentiment_filtered
                    and retrieval.pages_requested == retrieval.pages_completed
                    and retrieval.pages_requested > 0
                    and retrieval.provider_coverage == "KNOWN"
                    and batch.state != "PROVIDER_UNAVAILABLE")
        origin = batch.origin if isinstance(batch.origin, DataOrigin) else DataOrigin.UNKNOWN
        providers.append({"provider_id": batch.provider_id, "state": batch.state,
                          "retrieval": asdict(retrieval), "complete": complete,
                          "origin": origin.value, "production_suitable": origin == DataOrigin.PRODUCTION,
                          "candidate_count": len(batch.items)})
        providers[-1]["error_code"] = batch.error_type if batch.error_type in (
            "HISTORICAL_UNSUPPORTED", "PROVIDER_FETCH_FAILED") else None
        eligible, excluded, deliveries = {}, [], 0
        for raw in batch.items:
            try:
                item = normalize_item(raw, batch.provider_id)
            except InvalidNews as error:
                excluded.append({"provider_id": batch.provider_id, "visible_for_discovery_and_audit": True,
                              "directionally_eligible": False, "reason": error.args[0]})
                continue
            row = {"item": _json(asdict(item)), "visible_for_discovery_and_audit": True,
                   "directionally_eligible": False, "claims": []}
            reason = _time_reason(item, cutoff, historical, system_time)
            if batch.state == "PROVIDER_UNAVAILABLE":
                reason = "PROVIDER_UNAVAILABLE"
            elif retrieval.sentiment_filtered:
                reason = "SENTIMENT_FILTERED_RETRIEVAL"
            row["reason"] = reason
            if not reason:
                # Exact redelivery cannot consume additional admission capacity.
                key = json.dumps(row["item"], sort_keys=True, ensure_ascii=True)
                deliveries += key in eligible
                eligible[key] = (item, row)
            else:
                excluded.append(row)
        # Resolve known article versions before admission as well: a bounded
        # slice must not resurrect an older body or hide a same-version conflict.
        latest_by_id = {}
        for candidate in eligible.values():
            latest_by_id.setdefault(candidate[0].item_id, []).append(candidate)
        current_candidates = []
        for rows in latest_by_id.values():
            latest = max(_version_time(i) for i, _ in rows)
            current = [(i, r) for i, r in rows if _version_time(i) == latest]
            conflict = len({i.content_hash for i, _ in current}) > 1
            for i, r in rows:
                reason = "SUPERSEDED_VERSION" if _version_time(i) != latest else "VERSION_CONFLICT" if conflict else None
                if reason:
                    r["reason"] = reason
                    excluded.append(r)
                else:
                    current_candidates.append((i, r))
        ordered = sorted(current_candidates, key=lambda pair: (
            pair[0].item_id, _version_time(pair[0]), pair[0].content_hash,
            json.dumps(pair[1]["item"], sort_keys=True)))
        admitted = ordered[:MAX_ITEMS_PER_PROVIDER]
        candidates.extend(admitted)
        audit.extend(row for _, row in admitted)
        # Discovery remains bounded too. Overflow is explicitly counted, never
        # allowed to evict eligible evidence or change its confidence.
        excluded.sort(key=lambda row: json.dumps(row, sort_keys=True))
        audit.extend(excluded[:MAX_ITEMS_PER_PROVIDER - len(admitted)])
        truncated = len(ordered) > MAX_ITEMS_PER_PROVIDER
        providers[-1].update(eligible_count=len(ordered), admitted_count=len(admitted),
            duplicate_delivery_count=deliveries, time_or_malformed_exclusion_count=len(excluded),
            discovery_overflow_count=max(0, len(excluded) - (MAX_ITEMS_PER_PROVIDER - len(admitted))),
            item_limit_exceeded=truncated)
        if truncated:
            providers[-1]["complete"] = False
            providers[-1]["retrieval"].update(truncated=True, pagination_complete=False)

    # Choose the latest eligible archived version. Future revisions never take
    # part in version conflicts, grouping, relationship resolution or freshness.
    versions = {}
    for item, row in candidates:
        versions.setdefault((item.provider_id, item.item_id), []).append((item, row))
    selected = []
    for key in sorted(versions):
        rows = versions[key]
        latest = max(_version_time(i) for i, _ in rows)
        current = [(i, r) for i, r in rows if _version_time(i) == latest]
        hashes = {i.content_hash for i, _ in current}
        for item, row in rows:
            if (item, row) not in current:
                row["reason"] = "SUPERSEDED_VERSION"
        if len(hashes) != 1:
            for _, row in current:
                row["reason"] = "VERSION_CONFLICT"
            continue
        selected.extend(current)

    # Article/story clustering is an audit dimension, separate from economic
    # event identity. It never deletes independently structured claims.
    story_groups = {}
    for item, row in selected:
        story = item.story_id or item.url or headline_key(item.title)
        row["story_key"] = story
        story_groups.setdefault(story, set()).add((item.provider_id, item.item_id))
    for _, row in selected:
        row["story_duplicate"] = len(story_groups[row["story_key"]]) > 1

    claims = []
    unverified_targets = {}
    for item, row in selected:
        if not item.claims:
            row["reason"] = "INCREMENTALITY_UNRESOLVED"
        for claim in item.claims:
            ca = {"claim_id": claim.claim_id, "economic_event_id": claim.economic_event_id,
                  "verification": claim.verification, "lifecycle": claim.lifecycle,
                  "relationship": claim.relationship, "target_event_id": claim.target_event_id,
                  "directionally_eligible": False, "reason": None}
            row["claims"].append(ca)
            matched, identity_reason = registry.resolve(symbol, claim.entities)
            ca["identity_reason"] = identity_reason
            reason = None
            if not matched:
                reason = identity_reason
            elif not (claim.structured and claim.economic_event_id and claim.identity_basis):
                reason = "INCREMENTALITY_UNRESOLVED"
            elif claim.lifecycle != "ACTIVE":
                reason = "INACTIVE_LIFECYCLE"
            elif claim.verification != "VERIFIED" or not claim.verification_basis:
                reason = "UNVERIFIED" if claim.verification != "DISPUTED" else "DISPUTED"
                if claim.verification == "UNVERIFIED":
                    unverified_targets[claim.economic_event_id] = min(
                        unverified_targets.get(claim.economic_event_id, item.published_at), item.published_at)
            elif TRUST_CAP[claim.verification_source_class] == 0:
                reason = "VERIFICATION_SOURCE_UNKNOWN"
            if reason:
                ca["reason"] = reason
                continue
            overlap = assess(claim, coverage, identity.company_id, cutoff, historical, system_time)
            ca["overlap"] = overlap
            claims.append({"claim": claim, "item": item, "row": row, "audit": ca})

    # Same-economic-event grouping, independent of wording/provider/article count.
    # Conflicting assertions need a later explicit relationship, never majority voting.
    groups = {}
    for entry in claims:
        groups.setdefault(entry["claim"].economic_event_id, []).append(entry)
    effective = {}
    for event_id in sorted(groups):
        entries = groups[event_id]
        signatures = {(e["claim"].category, e["claim"].effect, e["claim"].materiality,
                       e["claim"].horizons, e["claim"].relationship,
                       e["claim"].target_event_id, e["claim"].lifecycle) for e in entries}
        if len(signatures) != 1:
            for e in entries:
                e["audit"]["reason"] = "CONTRADICTORY_EVENT"
            continue
        provenance_fields = ("identity_basis", "fact_basis", "materiality_basis",
                             "verification_basis", "distinct_basis", "independence_basis", "official_reference")
        if any(len({getattr(e["claim"], name) for e in entries if getattr(e["claim"], name)}) > 1
               for name in provenance_fields):
            for e in entries:
                e["audit"]["reason"] = "CONFLICTING_EVENT_PROVENANCE"
            continue
        # Deterministic canonical representative; article repetition adds no weight.
        entries.sort(key=lambda e: (e["item"].published_at, e["item"].provider_id,
                                    e["item"].item_id, e["claim"].claim_id))
        # Qualification must be supported together by an actual member. Missing
        # copy fields do not contradict existing proof, but partial proofs are
        # never blindly unioned into invented support.
        supported = [e for e in entries if e["claim"].independence_basis
                     and e["audit"]["overlap"] == "DISTINCT_SUPPORTED"
                     and e["claim"].fact_basis and e["claim"].materiality_basis]
        chosen = supported[0] if supported else entries[0]
        chosen["copies"] = entries
        chosen["event_time"] = min(e["item"].published_at for e in entries)
        chosen["audit"]["qualification_sources"] = sorted({
            (e["item"].provider_id, e["item"].item_id, e["claim"].claim_id) for e in supported})
        effective[event_id] = chosen
        for copy in entries:
            if copy is not chosen:
                copy["audit"]["reason"] = "DUPLICATE_ECONOMIC_EVENT"

    # Explicit response chains. A verified denial is a published response, not
    # proof of an opposite economic fact. It suppresses the target only.
    replaced, unresolved, response_components = resolve_responses(
        effective, {key: time for key, time in unverified_targets.items() if key not in groups})

    # Story collisions across purported event IDs cannot manufacture independence.
    stories = {}
    for event_id, entry in effective.items():
        item = entry["item"]
        # Claim ID preserves safely separated facts within one structured article.
        for story in (item.story_id, item.url, headline_key(item.title)):
            if story:
                c = entry["claim"]
                stories.setdefault((story, c.category, c.effect, c.fact_basis), set()).add(event_id)
    collisions = set().union(*(ids for ids in stories.values() if len(ids) > 1)) if stories else set()
    scored = []
    for event_id in sorted(effective):
        entry = effective[event_id]
        claim, item, ca = entry["claim"], entry["item"], entry["audit"]
        reason = None
        if event_id in replaced:
            reason = "REPLACED_BY_RESPONSE"
        elif event_id in unresolved:
            reason = "UNRESOLVED_RELATIONSHIP"
        elif claim.relationship == "DENIES":
            reason = "DENIAL_NO_OPPOSITE_VOTE"
        elif claim.lifecycle != "ACTIVE":
            reason = "INACTIVE_LIFECYCLE"
        elif event_id in collisions:
            reason = "STORY_IDENTITY_CONFLICT"
        elif any(e["audit"]["overlap"] == "CONFIRMED_OVERLAP" for e in entry["copies"]):
            reason = "CONFIRMED_OVERLAP"
        elif ca["overlap"] != "DISTINCT_SUPPORTED":
            reason = ca["overlap"]
        elif not claim.independence_basis:
            reason = "INDEPENDENCE_UNRESOLVED"
        facts, interpret_reason = interpretation(claim, (cutoff - entry["event_time"]).total_seconds() / 86400)
        reason = reason or interpret_reason
        ca["reason"] = reason
        if not reason:
            ca.update(facts)
            ca["directionally_eligible"] = facts["direction"] != 0
            ca["included_as_evidence"] = True
            entry["row"]["directionally_eligible"] |= ca["directionally_eligible"]
            # Verification origin class, not syndicated publisher identity.
            ca["confidence"] = min(TRUST_CAP[e["claim"].verification_source_class] for e in entry["copies"])
            scored.append(entry)

    coverage_cap = 100.0 if providers and all(p["complete"] for p in providers) else 50.0
    horizons = {}
    for horizon in HORIZONS:
        applicable = [e for e in scored if horizon in e["audit"]["horizons"]]
        terms = [e["audit"]["strength"] for e in applicable]
        # Fixed four-event capacity. Many stories cannot create unlimited strength.
        total = max(-1.0, min(1.0, fsum(terms) / 4.0))
        confidence = min([coverage_cap] + [e["audit"]["confidence"] for e in applicable]) if applicable else 0.0
        horizons[horizon] = {"available": bool(applicable),
            "score": 50.0 + 50.0 * total if applicable else None,
            "confidence": confidence, "state": "VALID_EVIDENCE" if applicable else "UNAVAILABLE",
            "metadata": {"event_ids": [e["claim"].economic_event_id for e in applicable],
                         "uncapped_strength": fsum(terms), "coverage_confidence_cap": coverage_cap}}
    reasons = Counter(r["reason"] for r in audit if r.get("reason"))
    reasons.update(c["reason"] for r in audit for c in r.get("claims", []) if c.get("reason"))
    if scored:
        state = "VALID_EVIDENCE"
    elif not providers or all(p["state"] == "PROVIDER_UNAVAILABLE" for p in providers):
        state = "PROVIDER_UNAVAILABLE"
    elif not audit:
        state = "MALFORMED_EVIDENCE" if any(p["state"] == "MALFORMED_EVIDENCE" for p in providers) else "CHECKED_EMPTY"
    elif set(reasons) <= {"STALE", "DUPLICATE_ECONOMIC_EVENT"} and "STALE" in reasons:
        state = "ONLY_STALE"
    elif set(reasons) <= {"CONFIRMED_OVERLAP", "DUPLICATE_ECONOMIC_EVENT"} and "CONFIRMED_OVERLAP" in reasons:
        state = "ONLY_CATALYST_OVERLAP"
    elif set(reasons) <= {"UNVERIFIED", "DISPUTED"} and reasons:
        state = "ONLY_UNVERIFIED"
    elif set(reasons) == {"DUPLICATE_ECONOMIC_EVENT"}:
        state = "ONLY_DUPLICATES"
    elif any("item" not in r for r in audit):
        state = "MALFORMED_EVIDENCE"
    else:
        state = "NO_RELEVANT_NEWS"
    origins = tuple(DataOrigin(value) for value in sorted({
        p.get("origin", DataOrigin.UNKNOWN.value) for p in providers}))
    return NewsResult(state, horizons, {
        "policy_version": POLICY_VERSION, "evaluation_time": cutoff.isoformat(),
        "mode": mode.value, "time_boundary": boundary.value,
        "providers": sorted(providers, key=lambda p: p.get("provider_id", "")),
        "data_origins": sorted({p.get("origin", DataOrigin.UNKNOWN.value) for p in providers}),
        "production_suitable": bool(providers) and all(p.get("production_suitable", False) for p in providers),
        "response_resolution": {"suppressed_event_ids": sorted(replaced),
                                "unresolved_response_ids": sorted(unresolved),
                                "unresolved_components": response_components},
        "story_clusters": [{"story_key": k, "article_ids": sorted(v)}
                           for k, v in sorted(story_groups.items())],
        "market_news_coverage_complete": False, "retrieval_complete": coverage_cap == 100,
        "confidence_kind": "HEURISTIC_EVIDENCE_QUALITY_NOT_PROBABILITY",
        "effective_event_count": len(scored), "exclusion_counts": dict(sorted(reasons.items())),
        "excluded_claim_count": sum(bool(c.get("reason")) for r in audit for c in r.get("claims", [])),
        "excluded_item_count": sum(bool(r.get("reason")) for r in audit),
        "source_contributions": {source: {
            h: fsum(e["audit"]["strength"] / 4 for e in scored
                    if e["item"].provider_id == source and h in e["audit"]["horizons"])
            for h in HORIZONS} for source in sorted({e["item"].provider_id for e in scored})},
        "items": sorted(audit, key=lambda r: json.dumps(r, sort_keys=True)),
        "event_contributions": [{"event_id": e["claim"].economic_event_id,
                                  "provider_id": e["item"].provider_id,
                                  "item_id": e["item"].item_id, **e["audit"]} for e in scored],
        "category_support": CATEGORY_SUPPORT,
    }, origins=origins)
