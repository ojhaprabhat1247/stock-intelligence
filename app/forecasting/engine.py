"""Pure bounded research layer. No providers, order APIs or decision mutations."""
from math import fsum, isfinite
from .calibration import heuristic_prior
from .models import ForecastCalibrationStatus, ForecastHorizon, ForecastResult
from .policy import (WEIGHTS, HORIZONS, BUSINESS, CURRENT_ONLY, MAX_AGE_DAYS, MATURITY,
    CONFLICT_PENALTY, REGIME_FACTORS, RISK_CONFIDENCE_FACTOR, LIMITED_HISTORY_FACTOR, FULL_HISTORY_RETURNS)
from .scenarios import build_scenarios


def finite(value, low=0., high=100.):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) and low <= value <= high


def time_valid(observed, available, now):
    try:
        return (observed is not None and available is not None and observed.utcoffset() is not None
                and available.utcoffset() is not None and observed <= available <= now)
    except (AttributeError, TypeError, ValueError):
        return False


def eligibility(item, inputs):
    if item is None:
        return "MISSING_EVIDENCE", 0.
    if item.reason:
        return item.reason, 0.
    if not all(finite(v) for v in (item.score, item.confidence, item.coverage, item.source_quality)):
        return "INVALID_OR_MISSING_NUMERIC_EVIDENCE", 0.
    if not item.coverage or not item.confidence or not item.source_quality or not item.source:
        return "INSUFFICIENT_EVIDENCE_PROVENANCE_OR_QUALITY", 0.
    if not time_valid(item.observed_at, item.available_at, inputs.evaluation_time):
        return "EVIDENCE_NOT_AVAILABLE_AS_OF", 0.
    if inputs.mode == "HISTORICAL_REPLAY" and (item.channel in CURRENT_ONLY or not item.historical_supported):
        return "HISTORICAL_SNAPSHOT_UNSUPPORTED", 0.
    age = (inputs.evaluation_time - item.observed_at).total_seconds() / 86400
    limit = MAX_AGE_DAYS[item.channel]
    if age > limit:
        return "STALE_EVIDENCE", 0.
    return None, 2 ** (-age / (limit / 2))


def valid_volatility(inputs):
    v = inputs.volatility
    if (v is None or not finite(v.daily_log_volatility, 0., 10.) or not isinstance(v.sample_count, int)
            or isinstance(v.sample_count, bool) or v.sample_count < 2 or not v.source
            or v.method != "SAMPLE_STD_DAILY_LOG_RETURNS"
            or not time_valid(v.observed_at, v.available_at, inputs.evaluation_time)
            or (inputs.evaluation_time - v.observed_at).total_seconds() > 7 * 86400
            or inputs.mode == "HISTORICAL_REPLAY" and not v.historical_supported):
        return None
    return v


def _regime(inputs):
    regime = inputs.regime
    if (regime is None or not regime.source or not time_valid(regime.observed_at, regime.available_at, inputs.evaluation_time)
            or (inputs.evaluation_time - regime.observed_at).total_seconds() > 7 * 86400
            or inputs.mode == "HISTORICAL_REPLAY" and not regime.historical_supported):
        return "UNAVAILABLE"
    return regime.state if regime.state in REGIME_FACTORS else "UNAVAILABLE"


def analyze_forecast(inputs):
    results = {}
    for horizon in ForecastHorizon:
        weights = WEIGHTS[horizon.value]
        candidates = {}
        for channel in weights:
            items = [e for e in inputs.evidence if e.channel == channel]
            has_horizons = any(e.horizon is not None for e in items)
            candidates[channel] = next((e for e in items if e.horizon == (horizon if has_horizons else None)), None)
        audit, seen_facts, contributions, reliabilities, conflicts = {}, set(), [], [], []
        # Canonical precedence: technical/business/valuation, catalyst, then news.
        order = sorted(weights, key=lambda c: (c in {"CATALYST", "NEWS"}, c == "NEWS", c))
        for channel in order:
            item, weight = candidates[channel], weights[channel]
            reason, freshness = eligibility(item, inputs)
            if channel == "LEADERSHIP":
                reason = "DERIVED_LEADERSHIP_OWNED_BY_RS"
            if not reason and seen_facts.intersection(item.fact_ids):
                reason = "DUPLICATE_FACT_OWNERSHIP"
            if not reason and weight > 0:
                seen_facts.update(item.fact_ids)
            c = item.coverage / 100 if not reason else 0.
            reliability = c * item.confidence / 100 * item.source_quality / 100 * freshness if not reason else 0.
            term = weight * reliability * (item.score - 50) if not reason else 0.
            audit[channel] = {"configured_weight": weight, "available": reason is None, "reason": reason,
                "raw_score": item.score if not reason else None, "coverage_contribution": weight * c * 100,
                "directional_contribution": term, "reliability": reliability, "freshness": freshness if not reason else 0.,
                "source": item.source if item else None, "observed_at": item.observed_at if item and time_valid(item.observed_at, item.available_at, inputs.evaluation_time) else None,
                "available_at": item.available_at if item and time_valid(item.observed_at, item.available_at, inputs.evaluation_time) else None,
                "state": item.state if not reason else "UNAVAILABLE"}
            contributions.append(term)
            reliabilities.append(weight * reliability)
        coverage = fsum(a["coverage_contribution"] for a in audit.values())
        positive = fsum(max(0., t) for t in contributions)
        negative = fsum(max(0., -t) for t in contributions)
        conflict = 2 * min(positive, negative) / (positive + negative) if positive + negative else 0.
        if conflict > 0:
            bulls = sorted(c for c, a in audit.items() if a["directional_contribution"] > 0)
            bears = sorted(c for c, a in audit.items() if a["directional_contribution"] < 0)
            conflicts.append(f"POSITIVE:{','.join(bulls)}; NEGATIVE:{','.join(bears)}")
        volatility = valid_volatility(inputs)
        history_factor = 1. if volatility and volatility.sample_count >= FULL_HISTORY_RETURNS else LIMITED_HISTORY_FACTOR
        regime = _regime(inputs)
        risk = inputs.risk_context
        risk_valid = (time_valid(risk.get("observed_at"), risk.get("available_at"), inputs.evaluation_time)
            and (inputs.mode != "HISTORICAL_REPLAY" or risk.get("historical_supported") is True))
        risk_factor = RISK_CONFIDENCE_FACTOR if risk_valid and risk.get("veto") is True else 1.
        confidence = 100 * MATURITY * fsum(reliabilities) * (1 - CONFLICT_PENALTY * conflict) * REGIME_FACTORS[regime] * history_factor * risk_factor
        anchor = (audit["TECHNICAL"]["available"] if horizon == ForecastHorizon.SHORT_TERM else
            any(audit[c]["available"] for c in BUSINESS) if horizon == ForecastHorizon.LONG_TERM else
            any(audit[c]["available"] for c in BUSINESS | {"TECHNICAL"}))
        usable = anchor and coverage >= HORIZONS[horizon.value]["min_coverage"] and confidence > 0
        score = max(0., min(100., 50 + fsum(contributions))) if usable else None
        state = ("UNAVAILABLE" if score is None else "STRONGLY_BULLISH" if score >= 75 else
                 "BULLISH" if score >= 57 else "STRONGLY_BEARISH" if score <= 25 else "BEARISH" if score <= 43 else "NEUTRAL")
        probability = heuristic_prior(score, confidence) if usable else None
        invalidation = ("Re-evaluate if the leading evidence reverses or becomes stale.",
            "Business deterioration, loss of relative strength or a regime change can invalidate the thesis.",
            "Execution stops and gates remain independently authoritative.")
        scenarios, ranges = build_scenarios(horizon, probability, volatility if usable else None, invalidation)
        warnings = list(inputs.warnings) + ["RESEARCH_PRIOR_NOT_STATISTICALLY_CALIBRATED"]
        if not usable:
            warnings.append("HORIZON_CORE_EVIDENCE_OR_COVERAGE_INSUFFICIENT")
        if regime == "UNAVAILABLE":
            warnings.append("MARKET_REGIME_UNAVAILABLE")
        if history_factor < 1:
            warnings.append("LIMITED_OR_UNVERIFIED_HISTORY")
        if not audit["SECTOR_RS"]["available"]:
            warnings.append("SECTOR_EVIDENCE_UNAVAILABLE")
        if ranges["status"] != "AVAILABLE":
            warnings.append(ranges["reason"])
        drivers = tuple({"channel": c, "contribution": a["directional_contribution"], "state": a["state"]}
            for c, a in sorted(audit.items(), key=lambda kv: (-abs(kv[1]["directional_contribution"]), kv[0]))
            if a["directional_contribution"] != 0)[:4]
        results[horizon.value.lower()] = ForecastResult(horizon, state, score, probability,
            confidence if usable else 0., coverage,
            ForecastCalibrationStatus.HEURISTIC_PRIOR if usable else ForecastCalibrationStatus.UNAVAILABLE,
            scenarios, ranges, invalidation, drivers, tuple(conflicts), tuple(dict.fromkeys(warnings)), audit,
            {"weighted_reliability": fsum(reliabilities), "conflict_ratio": conflict, "maturity": MATURITY,
             "regime": regime, "regime_factor": REGIME_FACTORS[regime], "history_factor": history_factor, "risk_factor": risk_factor})
    return results
