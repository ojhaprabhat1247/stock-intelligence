"""Read-only Discovery V1 integration for completed scan records.

This module deliberately decorates records only after the Decision Engine has
published its final execution state.  Discovery may rank research candidates;
it never writes execution authority.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from math import isfinite
from typing import Any, Iterable, Mapping

from app.discovery.engine import DiscoveryEngine, rank_candidates
from app.discovery.evidence import (
    business_evidence,
    capital_evidence,
    catalyst_evidence,
    rs_evidence,
    technical_evidence,
    unavailable,
)
from app.discovery.models import (
    DiscoveryCandidate,
    DiscoveryEvidence,
    DiscoveryLane,
    EvidenceFamily,
)
from app.discovery.outputs import result_to_dict
from app.analysis.sector_rotation.adapter import sector_evidence


def _as_utc(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value.astimezone(timezone.utc)


def _record_time(record: Mapping[str, Any], requested: datetime | None) -> datetime | None:
    explicit = _as_utc(requested)
    if explicit is not None:
        return explicit
    technical_v2 = record.get("technical_v2")
    if isinstance(technical_v2, Mapping):
        for key in ("as_of", "available_at"):
            parsed = _as_utc(technical_v2.get(key))
            if parsed is not None:
                return parsed
    timestamps = record.get("data_timestamps")
    if isinstance(timestamps, Mapping):
        return _as_utc(timestamps.get("stock"))
    return None


def _technical_times(technical_v2: Mapping[str, Any], evaluation_time: datetime) -> tuple[datetime | None, datetime | None]:
    return (
        _as_utc(technical_v2.get("as_of")) or evaluation_time,
        _as_utc(technical_v2.get("available_at")),
    )


def _fundamental_time(record: Mapping[str, Any]) -> datetime | None:
    fundamental = record.get("fundamental")
    if isinstance(fundamental, Mapping):
        return _as_utc(fundamental.get("source_timestamp"))
    return None


def _catalyst_input(record: Mapping[str, Any]) -> Mapping[str, Any] | None:
    candidate = record.get("catalyst_evidence")
    if isinstance(candidate, Mapping) and candidate.get("score") is not None:
        return candidate
    # News is intentionally not added as an independent seventh vote.  The
    # existing catalyst channel remains the sole supporting-evidence owner.
    return None


def _valid_technical_score(technical_v2: Mapping[str, Any]) -> bool:
    scorecard = technical_v2.get("technical_score")
    if not isinstance(scorecard, Mapping):
        return False
    value = scorecard.get("score")
    if isinstance(value, bool):
        return False
    try:
        value = float(value)
    except (TypeError, ValueError):
        return False
    return isfinite(value) and 0.0 <= value <= 100.0


def _severe_risk(record: Mapping[str, Any]) -> bool:
    """Read explicit risk rejections from the existing plan/decision schema.

    WAIT_FOR_STRUCTURE and a generic veto also represent missing entry evidence;
    neither alone establishes severe independent risk. V2 carries explicit
    sizing/stop failures in the reason of its WAIT_FOR_STRUCTURE plan.
    """
    plan = record.get("trade_plan")
    if isinstance(plan, Mapping):
        if plan.get("status") == "REJECT":
            return True
        if plan.get("status") == "WAIT_FOR_STRUCTURE" and plan.get("reason") in (
            "REJECT_TOO_WIDE", "ZERO_POSITION_SIZE", "INSUFFICIENT_RISK_REWARD",
        ):
            return True

    # apply_decision_engine publishes both the full audit and UI-facing fields.
    for decision in (record, record.get("decision_engine")):
        if not isinstance(decision, Mapping):
            continue
        if (decision.get("decision_state") == "AVOID"
                and decision.get("decision_reason") == "SEVERE_FUNDAMENTAL_RISK"):
            return True
        prediction = decision.get("main_prediction")
        gate = prediction.get("risk_gate") if isinstance(prediction, Mapping) else None
        if (isinstance(gate, Mapping) and gate.get("status") == "REJECT"
                and gate.get("veto") is True):
            return True
    return False


def _severe_illiquidity(record: Mapping[str, Any]) -> bool:
    """No authoritative severe-liquidity classification exists in scan records.

    V2's UNRELIABLE_EXECUTION_VOLUME means insufficient execution evidence, not
    proven illiquidity. Do not infer a liquidity veto from it, volume, or WAIT.
    """
    return False


def build_discovery_candidate(
    record: Mapping[str, Any],
    *,
    evaluation_time: datetime | None = None,
    strict_replay: bool = False,
) -> DiscoveryCandidate | None:
    """Translate verified scan artefacts into exactly one evidence per family."""
    if not isinstance(record, Mapping):
        raise ValueError("Discovery record must be a mapping.")
    technical_v2 = record.get("technical_v2")
    if not isinstance(technical_v2, Mapping):
        return None
    resolved_time = _record_time(record, evaluation_time)
    if resolved_time is None:
        return None

    observed_at, available_at = _technical_times(technical_v2, resolved_time)
    evidence: list[DiscoveryEvidence] = [
        # This passes technical_score only: V2's legacy discovery composite is
        # deliberately excluded because it embeds relative-strength inputs.
        technical_evidence(
            technical_v2.get("technical_score"),
            observed_at=observed_at,
            available_at=available_at,
        ),
        rs_evidence(
            record.get("market_rs"),
            EvidenceFamily.MARKET_RS,
            observed_at=observed_at,
            available_at=available_at,
        ),
        # V1 classification providers are current-only. Retrieval timestamps
        # cannot establish the historical sector behind stock-versus-sector RS.
        unavailable(
            EvidenceFamily.SECTOR_RS,
            "HISTORICAL_SECTOR_CLASSIFICATION_UNAVAILABLE",
            source="SECTOR_CLASSIFICATION",
        ) if strict_replay and "sector_classification" in record else sector_evidence(
            record,
            observed_at=observed_at,
            available_at=available_at,
        ),
    ]

    if strict_replay:
        evidence.extend((
            unavailable(
                EvidenceFamily.BUSINESS_TRAJECTORY,
                "HISTORICAL_AS_OF_FUNDAMENTALS_UNAVAILABLE",
                source="FUNDAMENTAL_SERVICE",
            ),
            unavailable(
                EvidenceFamily.CAPITAL_QUALITY,
                "HISTORICAL_AS_OF_FUNDAMENTALS_UNAVAILABLE",
                source="FUNDAMENTAL_SERVICE",
            ),
        ))
    else:
        fundamental = record.get("fundamental")
        fundamental_at = _fundamental_time(record)
        evidence.append(
            business_evidence(
                fundamental if isinstance(fundamental, dict) else None,
                observed_at=fundamental_at,
                available_at=fundamental_at,
            )
        )
        evidence.append(
            capital_evidence(
                record.get("_discovery_v1_fundamental_analysis"),
                observed_at=fundamental_at,
                available_at=fundamental_at,
            )
        )

    catalyst = _catalyst_input(record)
    catalyst_at = None
    if catalyst is not None:
        metadata = catalyst.get("metadata")
        if isinstance(metadata, Mapping):
            catalyst_at = _as_utc(metadata.get("as_of"))
    if strict_replay and catalyst is not None and catalyst_at is None:
        evidence.append(
            unavailable(
                EvidenceFamily.CATALYST_SUPPORT,
                "HISTORICAL_CATALYST_AVAILABILITY_UNVERIFIED",
                source="CATALYST",
            )
        )
    else:
        evidence.append(
            catalyst_evidence(
                dict(catalyst) if catalyst is not None else None,
                observed_at=catalyst_at,
                available_at=catalyst_at,
            )
        )

    symbol = str(record.get("symbol", "")).strip().upper()
    return DiscoveryCandidate(
        symbol=symbol,
        evaluation_time=resolved_time,
        evidence=tuple(evidence),
        core_data_valid=_valid_technical_score(technical_v2),
        severe_risk=_severe_risk(record),
        severe_illiquidity=_severe_illiquidity(record),
        execution_state=record.get("decision_state") or record.get("execution_status"),
    )


def apply_discovery_v1(
    records: Iterable[dict],
    *,
    evaluation_time: datetime | None = None,
    strict_replay: bool = False,
) -> list[dict]:
    """Decorate V2 records and return deterministically ranked retained results.

    The existing ``record['discovery']`` compatibility payload is never altered.
    Internal fundamental analysis is removed before results leave the runner.
    """
    engine = DiscoveryEngine()
    prepared: list[tuple[dict, DiscoveryCandidate, dict[DiscoveryLane, Any]]] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        try:
            candidate = build_discovery_candidate(
                record,
                evaluation_time=evaluation_time,
                strict_replay=strict_replay,
            )
            if candidate is None:
                continue
            lanes = {
                lane: engine.evaluate(candidate, lane=lane, strict_replay=strict_replay)
                for lane in DiscoveryLane
            }
            prepared.append((record, candidate, lanes))
        finally:
            # Never expose a raw FundamentalAnalysis object in the public scan
            # output.  It is an intra-run adapter input only.
            record.pop("_discovery_v1_fundamental_analysis", None)

    primary_results = [lanes[DiscoveryLane.EMERGING_LEADER] for _, _, lanes in prepared]
    retained_ranks = {
        item.symbol: item
        for item in rank_candidates([item for item in primary_results if item.retained])
    }

    ranked_payload: list[dict] = []
    for record, candidate, lanes in prepared:
        primary = lanes[DiscoveryLane.EMERGING_LEADER]
        ranked_primary = retained_ranks.get(primary.symbol, primary)
        lanes[DiscoveryLane.EMERGING_LEADER] = ranked_primary

        # Keep the original payload and publish an explicit alias for audit
        # consumers; do not repurpose the established compatibility key.
        if isinstance(record.get("discovery"), Mapping):
            record["technical_discovery_v2"] = dict(record["discovery"])
        record["discovery_v1"] = result_to_dict(ranked_primary)
        record["discovery_v1_lanes"] = {
            lane.value: result_to_dict(result)
            for lane, result in lanes.items()
        }
        if ranked_primary.retained:
            ranked_payload.append(record["discovery_v1"])

    return sorted(
        ranked_payload,
        key=lambda item: (item["rank"], item["symbol"]),
    )
