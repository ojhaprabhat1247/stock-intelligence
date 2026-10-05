from dataclasses import asdict
from datetime import datetime
from enum import Enum
from hashlib import sha256
import json
from math import isfinite
from types import SimpleNamespace
from .models import ForecastHorizon, ForecastResult
from .scenarios import build_scenarios
from .engine import finite, time_valid
from .policy import ENGINE_VERSION, POLICY_VERSION, SCHEMA_VERSION, HORIZONS


def plain(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [plain(v) for v in value]
    if isinstance(value, float) and not isfinite(value):
        return None
    return value


def forecast_output(inputs, results):
    reference = dict(inputs.reference)
    if (not inputs.evaluation_time or not finite(reference.get("value"), .000000001, 1e15)
            or not reference.get("source")
            or not time_valid(reference.get("as_of"), reference.get("available_at"), inputs.evaluation_time)
            or (inputs.evaluation_time - reference["as_of"]).total_seconds() > 7 * 86400):
        reference = {}
    horizons = {}
    for key, result in results.items():
        item = plain(asdict(result))
        distribution = item["probability_estimate"]
        item.update(distribution or dict(upside_probability=None, neutral_probability=None, downside_probability=None))
        item["horizon_label"] = HORIZONS[result.horizon.value]["label"]
        item["probability_kind"] = "RESEARCH_HEURISTIC_PRIOR_NOT_EMPIRICAL_FREQUENCY"
        item["display_percent"] = None
        if distribution:
            up, down = round(distribution["upside_probability"] * 100), round(distribution["downside_probability"] * 100)
            item["display_percent"] = {"upside_probability": up, "neutral_probability": 100 - up - down, "downside_probability": down}
        item["evaluation_contract"] = {"forward_sessions": HORIZONS[result.horizon.value]["evaluation_sessions"],
            "outcome": "SIMPLE_CLOSE_TO_CLOSE_RETURN", "neutral_band_pct": item["expected_range"].get("neutral_band_pct"),
            "label_eligible": bool(reference) and distribution is not None and item["expected_range"]["status"] == "AVAILABLE",
            "costs_included": False, "tail_coverage_claimed": False, "labels_observed": False}
        horizons[key] = item
    states = {k: r.state for k, r in results.items()}
    available = {k: v for k, v in states.items() if v != "UNAVAILABLE"}
    directions = {k: (1 if "BULLISH" in v else -1 if "BEARISH" in v else 0) for k, v in available.items()}
    alignment = ("UNAVAILABLE" if not available else "PARTIAL" if len(available) < 3 else
                 "ALIGNED" if len(set(directions.values())) == 1 else "DIVERGENT")
    risk = dict(inputs.risk_context)
    if (not inputs.evaluation_time or not time_valid(risk.get("observed_at"), risk.get("available_at"), inputs.evaluation_time)
            or inputs.mode == "HISTORICAL_REPLAY" and risk.get("historical_supported") is not True):
        risk = {"status": "UNAVAILABLE", "reason": "RISK_CONTEXT_NOT_VERIFIED_AS_OF", "risk_adjusted": False}
    else:
        risk = {**risk, "status": "AVAILABLE", "risk_adjusted": risk.get("veto") is True}
    risk = plain(risk)
    result = {**horizons, "symbol": inputs.symbol, "evaluation_time": inputs.evaluation_time.isoformat() if inputs.evaluation_time else None,
        "mode": inputs.mode, "engine_version": ENGINE_VERSION, "policy_version": POLICY_VERSION,
        "reference_price": plain(reference),
        "schema_version": SCHEMA_VERSION, "source_versions": plain(dict(inputs.source_versions)),
        "cross_horizon_summary": states, "horizon_alignment": alignment,
        "divergence_reason": ("Horizon ownership differs across technical, business and event evidence."
            if len(set(directions.values())) > 1 else "Some horizons lack core evidence." if alignment == "PARTIAL" else None),
        "dominant_risks": sorted(set([w for r in results.values() for w in r.warnings]
            + (["EXECUTION_RISK_VETO_REMAINS_ACTIVE"] if risk.get("veto") else []))),
        "risk_context": risk, "execution_authority": False}
    result["forecast_id"] = sha256(json.dumps(result, sort_keys=True, allow_nan=False).encode()).hexdigest()
    return result


def unavailable_output(symbol, mode, reason):
    # Serialization-only context. It is never fed to the engine with a fake clock.
    context = SimpleNamespace(symbol=symbol, mode=mode, evaluation_time=None, reference={},
                              risk_context={}, source_versions={})
    results = {}
    for horizon in ForecastHorizon:
        scenarios, ranges = build_scenarios(horizon, None, None, ())
        results[horizon.value.lower()] = ForecastResult(horizon, scenarios=scenarios,
                                                       expected_range=ranges, warnings=(reason,))
    return {**forecast_output(context, results), "state": "UNAVAILABLE", "reason": reason}
