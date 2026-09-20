from __future__ import annotations

from dataclasses import asdict

from app.discovery.models import DiscoveryResult


def result_to_dict(result: DiscoveryResult) -> dict:
    payload = asdict(result)
    payload["lane"] = result.lane.value
    payload["state"] = result.state.value
    payload["evaluation_time"] = result.evaluation_time.isoformat()
    payload["score"] = round(result.score, 2)
    payload["confidence"] = round(result.confidence, 2)
    payload["coverage"] = round(result.coverage, 2)
    return payload


def build_discovery_output(results: list[DiscoveryResult]) -> dict:
    retained = [item for item in results if item.retained]
    blocked = [item for item in results if item.state.value == "BLOCKED"]
    return {
        "candidate_count": len(results),
        "retained_count": len(retained),
        "blocked_count": len(blocked),
        "candidates": [result_to_dict(item) for item in results],
    }
