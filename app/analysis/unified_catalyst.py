"""Single catalyst aggregation boundary; no decision-weight or calibration policy."""
from __future__ import annotations

from dataclasses import dataclass, field, replace, asdict
from datetime import datetime, timezone
from math import isfinite
from typing import Any

from app.analysis.catalyst_adapter import financial_history_to_catalyst_events
from app.analysis.catalyst_engine import CatalystEvent, CatalystResult, analyze_catalysts
from app.catalysts.announcement_service import AnnouncementService
from app.fundamentals.annual_revenue import latest_annual_revenue


@dataclass(frozen=True)
class EventRelationship:
    economic_event_id: str | None = None
    supersedes_event_id: str | None = None
    cancels_event_id: str | None = None
    revision_status: str = "UNKNOWN"


@dataclass(frozen=True)
class SourceBatch:
    channel: str
    events: tuple[CatalystEvent, ...] = ()
    state: str = "CHECKED_NO_EVENTS"
    audit: dict[str, Any] = field(default_factory=dict)


def _utc(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime) or value.tzinfo is None:
        return None
    return value.astimezone(timezone.utc)


def aggregate_catalysts(batches: tuple[SourceBatch, ...], *, as_of: datetime,
                       historical: bool = False) -> CatalystResult:
    """Resolve only explicit relationships. Unknown identity is not independence."""
    cutoff = _utc(as_of)
    if cutoff is None:
        raise ValueError("as_of must be timezone-aware")
    retained: dict[str, CatalystEvent] = {}
    conflicted_ids: set[str] = set()
    discarded: list[dict] = []
    audit_events: list[dict] = []
    sources = {}
    for batch in batches:
        usable = 0
        for event in (() if batch.state in {"PROVIDER_UNAVAILABLE", "DISABLED"} else batch.events):
            reason = None
            if not isinstance(event, CatalystEvent):
                discarded.append({"source_channel": batch.channel, "reason": "MALFORMED_EVENT"})
                continue
            meta = event.metadata
            rejected_identity = {"source_channel": batch.channel}
            if isinstance(event.event_id, str):
                rejected_identity["event_id"] = event.event_id
            if not isinstance(meta, dict) or not isinstance(meta.get("relationship", {}), dict):
                discarded.append({**rejected_identity, "reason": "MALFORMED_METADATA"})
                continue
            relation = meta.get("relationship", {})
            # IDs/statuses are optional nonempty strings, never coerced objects.
            if any(value is not None and (not isinstance(value, str) or not value.strip())
                   for key, value in relation.items() if key in EventRelationship.__dataclass_fields__):
                discarded.append({**rejected_identity, "reason": "MALFORMED_RELATIONSHIP"})
                continue
            # event_value is the schema's monetary amount: finite nonnegative
            # int/float or None. Numeric strings and booleans are not amounts.
            value = meta.get("event_value")
            symbol = meta.get("symbol")
            if (symbol is not None and (not isinstance(symbol, str) or not symbol.strip())
                    or value is not None and (isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or (isinstance(value, float) and not isfinite(value)) or value < 0)):
                discarded.append({**rejected_identity, "reason": "MALFORMED_GROUPING_METADATA"})
                continue
            published = _utc(event.published_at)
            seen = _utc(meta.get("first_seen_at") or meta.get("observed_at"))
            verified_time = meta.get("publication_time_verified", True)
            if (not isinstance(event.event_id, str) or not event.event_id
                    or not isinstance(event.event_type, str) or not event.event_type
                    or not isinstance(event.direction, str)
                    or event.direction not in {"POSITIVE", "NEGATIVE", "NEUTRAL"}
                    or not all(isinstance(x, (int, float)) and not isinstance(x, bool)
                               and 0 <= x <= 100 and isfinite(x)
                               for x in (event.materiality, event.confidence))):
                reason = "MALFORMED_EVENT"
            elif historical and not meta.get("historical_replay_supported", False):
                reason = "HISTORICAL_SNAPSHOT_UNSUPPORTED"
            elif not verified_time and (historical or seen is None):
                reason = "PUBLICATION_TIME_UNVERIFIED"
            elif verified_time and published is None:
                reason = "PUBLICATION_TIME_MISSING"
            elif any(t > cutoff for t in (published, seen) if t is not None):
                reason = "NOT_AVAILABLE_AS_OF"
            audit_events.append({"source_channel": batch.channel, **asdict(event)})
            if reason:
                discarded.append({**rejected_identity, "reason": reason})
                continue
            usable += 1
            event = replace(event, published_at=published, metadata={**meta, "source_channel": batch.channel,
                                            "independence": meta.get("independence", "UNKNOWN")})
            if event.event_id in conflicted_ids:
                continue
            if event.event_id in retained:
                # Identical re-delivery is idempotent; conflicting identity is unsafe.
                if retained[event.event_id] != event:
                    discarded.append({"event_id": event.event_id, "reason": "IDENTITY_CONFLICT"})
                    retained.pop(event.event_id)
                    conflicted_ids.add(event.event_id)
                continue
            retained[event.event_id] = event
        state = batch.state
        if state not in {"PROVIDER_UNAVAILABLE", "DISABLED"}:
            state = "VALID_EVIDENCE" if usable else (
                "EVENTS_UNUSABLE" if batch.events or batch.audit.get("unusable")
                else "CHECKED_NO_EVENTS")
        sources[batch.channel] = {"state": state, **batch.audit, "time_valid_count": usable}

    # Resolve against the complete time-valid set, independent of delivery order.
    suppressed: set[str] = set()
    claims: dict[str, list[str]] = {}
    for event_id, event in retained.items():
        rel = event.metadata.get("relationship", {})
        target = rel.get("supersedes_event_id") or rel.get("cancels_event_id")
        if not target:
            continue
        old = retained.get(target)
        if (old is None or target == event_id or _utc(event.published_at) is None
                or _utc(old.published_at) is None or event.published_at <= old.published_at
                or event.metadata.get("symbol") != old.metadata.get("symbol")
                or (rel.get("cancels_event_id") and event.direction != "NEGATIVE")):
            suppressed.add(event_id)
            discarded.append({"event_id": event_id, "reason": "UNRESOLVED_RELATIONSHIP"})
        else:
            claims.setdefault(target, []).append(event_id)
    for target, revisions in claims.items():
        if len(revisions) == 1:
            suppressed.add(target)
            discarded.append({"event_id": target, "reason": "REPLACED_BY_RELATIONSHIP",
                              "replacement": revisions[0]})
        else:
            suppressed.update(revisions)
            suppressed.add(target)
            discarded.append({"event_id": target, "reason": "AMBIGUOUS_REVISIONS",
                              "unresolved": revisions})

    # Explicit same-economic-event groups contribute once. Conflicting group
    # assertions require an explicit revision relationship rather than a guess.
    groups: dict[str, list[CatalystEvent]] = {}
    for key, event in retained.items():
        if key not in suppressed:
            economic_id = event.metadata.get("relationship", {}).get("economic_event_id")
            group = f"{event.metadata.get('symbol')}:{economic_id}" if economic_id else key
            groups.setdefault(group, []).append(event)
    effective = []
    for group, events in groups.items():
        signatures = {(e.direction, e.event_type, e.metadata.get("event_value")) for e in events}
        if len(signatures) > 1:
            discarded.append({"group": group, "reason": "UNRESOLVED_ECONOMIC_GROUP"})
            continue
        selected = max(events, key=lambda e: (e.confidence, e.materiality, e.event_id))
        # Repeated reports must not refresh an established event's age.
        times = [e.published_at for e in events if e.published_at is not None]
        effective.append(replace(selected, published_at=min(times) if times else None))
        for event in events:
            if event.event_id != selected.event_id:
                discarded.append({"event_id": event.event_id, "reason": "SAME_ECONOMIC_EVENT"})

    result = analyze_catalysts(effective, now=cutoff)
    for channel, source_audit in sources.items():
        source_audit["effective_count"] = sum(
            e.metadata.get("source_channel") == channel for e in effective)
        if source_audit["state"] == "VALID_EVIDENCE" and not source_audit["effective_count"]:
            source_audit["state"] = "EVENTS_UNUSABLE"
    contributions: dict[str, dict[str, float]] = {}
    for event in result.metadata.get("events", []):
        source = event["metadata"]["source_channel"]
        totals = contributions.setdefault(source, {"total_strength": 0.0, "signed_strength": 0.0})
        totals["total_strength"] += event["effective_strength"]
        direction = {"POSITIVE": 1, "NEGATIVE": -1, "NEUTRAL": 0}[event["direction"]]
        totals["signed_strength"] += direction * event["effective_strength"]
    directions = {e.direction for e in effective}
    return replace(result, metadata={**result.metadata,
        "unified_version": "unified-catalyst-v1.0", "as_of": cutoff.isoformat(),
        "historical": historical, "provider_states": sources,
        "input_events": audit_events, "discarded_events": discarded,
        "effective_event_ids": [e.event_id for e in effective],
        "source_contributions": contributions,
        "evidence_state": ("BALANCED_OR_CONTRADICTORY_EVIDENCE"
                           if {"POSITIVE", "NEGATIVE"} <= directions
                           else "VALID_EVIDENCE" if result.available else "NO_USABLE_EVIDENCE"),
        "confidence_kind": "HEURISTIC_EVIDENCE_QUALITY", "prediction_probability": None,
        "materiality_calibrated_across_sources": False,
        "novelty_assessed": False, "independence_proven": False,
    })


class UnifiedCatalystService:
    def __init__(self, announcement_provider=None, announcement_service=None):
        self.announcement_provider = announcement_provider
        self.announcement_service = announcement_service or AnnouncementService()

    def analyze(self, symbol, history=None, *, as_of=None, results_state=None,
                mode=None, evaluation_time=None):
        # Legacy as_of continues to request replay. Explicit mode separates the
        # evaluation clock from retrieval intent without changing old callers.
        if mode is not None and mode not in ("LIVE", "HISTORICAL_REPLAY"):
            raise ValueError("Unsupported evaluation mode")
        if as_of is not None and (mode == "LIVE" or evaluation_time is not None):
            raise ValueError("as_of cannot be combined with LIVE/evaluation_time")
        historical = mode == "HISTORICAL_REPLAY" if mode is not None else as_of is not None
        if historical and as_of is None and evaluation_time is None:
            raise ValueError("Historical replay requires an evaluation time")
        cutoff = evaluation_time or as_of or datetime.now(timezone.utc)
        if _utc(cutoff) is None:
            raise ValueError("evaluation time must be timezone-aware")
        results = []
        try:
            for event in financial_history_to_catalyst_events(history):
                # Board/history timestamps are not proven result publication times.
                results.append(replace(event, metadata={**event.metadata,
                    "publication_time_verified": False, "historical_replay_supported": False,
                    "observed_at": cutoff.isoformat() if not historical else None,
                    "first_seen_at": None,
                    "timestamp_basis": "LATEST_HISTORY_BOARD_MEETING_PROXY",
                    "source_channel": "RESULTS", "economic_event_id": event.event_id,
                    "evidence_semantics": "DISCLOSED_FINANCIAL_CHANGE_NOT_QUALITY_SCORE",
                    "expectation_surprise_available": False,
                    "reused_financial_evidence": ["revenue", "profit", "margin", "eps"],
                }))
            result_batch = SourceBatch("RESULTS", tuple(results),
                results_state or ("PROVIDER_UNAVAILABLE" if history is None else "CHECKED_NO_EVENTS"))
        except Exception as error:
            result_batch = SourceBatch("RESULTS", state="EVENTS_UNUSABLE",
                                      audit={"unusable": True, "error_type": type(error).__name__})
        if self.announcement_provider is None:
            announcement_batch = SourceBatch("NSE_ANNOUNCEMENT", state="DISABLED")
        elif historical:
            # Live endpoint/latest revenue cannot certify historical snapshots.
            announcement_batch = SourceBatch("NSE_ANNOUNCEMENT", state="EVENTS_UNUSABLE",
                audit={"unusable": True, "limitation": "LIVE_PROVIDER_HAS_NO_AS_OF_SNAPSHOT"})
        else:
            try:
                raw = self.announcement_provider.get(symbol)
                processing = self.announcement_service.process_with_audit(raw,
                    annual_revenue_crore=latest_annual_revenue(history).revenue_crore)
                announcement_batch = SourceBatch("NSE_ANNOUNCEMENT", processing.events,
                    audit={"processing": processing.audit.as_dict(),
                           "unusable": bool(processing.audit.malformed_count),
                           "mixed_content_extraction": "UNSUPPORTED_RESULTS_FILINGS_EXCLUDED"})
            except Exception as error:
                announcement_batch = SourceBatch("NSE_ANNOUNCEMENT", state="PROVIDER_UNAVAILABLE",
                                                 audit={"error_type": type(error).__name__})
        return aggregate_catalysts((result_batch, announcement_batch), as_of=cutoff,
                                  historical=historical)
