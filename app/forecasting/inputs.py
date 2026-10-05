"""Adapters for existing accepted evidence. No fetching or synthetic clocks."""
from dataclasses import replace
from datetime import datetime, time, timezone
from math import log
from statistics import stdev

from app.analysis.decision_engine import _fundamental_channels
from app.analysis.fundamental_evidence import build_fundamental_evidence
from app.fundamentals.fundamental_engine import analyze_fundamentals
from app.fundamentals.fundamental_service import FundamentalServiceResult
from app.valuation.inputs import eligible_history
from app.valuation.inputs import day
from app.valuation.policy import POLICY as VALUATION_INPUT_POLICY
from .engine import finite, time_valid
from .models import ForecastEvidence, ForecastHorizon, ForecastInputs, ForecastRegime, ForecastVolatility
from .policy import BUSINESS, FULL_HISTORY_RETURNS


def utc(value):
    try:
        value = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
        if isinstance(value, datetime) and value.utcoffset() is not None:
            return value.astimezone(timezone.utc)
    except (ValueError, TypeError):
        pass
    return None


def unavailable(channel, reason, horizon=None):
    return ForecastEvidence(channel, reason=reason, horizon=horizon)


def channel_evidence(channel, value, observed, available, source, *, coverage=100., historical=False,
                     horizon=None, facts=()):
    if not isinstance(value, dict) or value.get("available") is not True or value.get("state") in {"UNKNOWN", "UNAVAILABLE"}:
        return unavailable(channel, "ACCEPTED_CHANNEL_UNAVAILABLE", horizon)
    return ForecastEvidence(channel, value.get("score"), value.get("confidence", 0.), coverage, 100.,
        observed, available, source, historical, horizon, tuple(sorted(set(facts))), value.get("state", "AVAILABLE"))


def rs_coverage(record, technical, name, channel):
    """Use explicit RS coverage or the fraction of valid V2 return periods.

    Confidence is an independent input to reliability, never a coverage source.
    The accepted channel's metadata may supply authoritative coverage; current
    V2 payloads instead expose the three expected 1M/3M/6M periods.
    """
    metadata = channel.get("metadata") or {}
    if "coverage" in metadata:
        coverage = metadata["coverage"]
        return coverage if finite(coverage) else 0.
    key = "market_rs" if name == "MARKET_RS" else "sector_rs"
    raw = record[key] if key in record else technical.get(key)
    if not isinstance(raw, dict):
        return 0.
    if "coverage" in raw:
        coverage = raw["coverage"]
        return coverage if finite(coverage) else 0.
    periods = raw.get("periods") or {}
    if not isinstance(periods, dict):
        return 0.
    valid = 0
    for period in ("1M", "3M", "6M"):
        value = periods.get(period)
        if (isinstance(value, dict) and value.get("state") not in {"UNKNOWN", "UNAVAILABLE"}
                and finite(value.get("relative_return"), -float("inf"), float("inf"))):
            valid += 1
    return 100. * valid / 3


def financial_evidence(history, symbol, now, mode):
    if mode == "HISTORICAL_REPLAY":
        return [unavailable(c, "HISTORICAL_AS_OF_FUNDAMENTALS_UNAVAILABLE") for c in sorted(BUSINESS)]
    try:
        h = eligible_history(history, symbol, now, VALUATION_INPUT_POLICY)
        analysis = analyze_fundamentals(h)
        result = FundamentalServiceResult(symbol, "AVAILABLE", analysis=analysis, history=h,
            source=h.source, source_timestamp=h.source_timestamp)
        channels = _fundamental_channels({"fundamental": build_fundamental_evidence(result)})
        output = []
        for value in channels:
            # Oldest of the latest contributing annual/quarter observations:
            # a fresh quarter must not refresh stale annual cash/capital data.
            periods = h.annual[-1:] + h.quarterly[-1:]
            if value.name == "CASH_FLOW":
                periods = h.annual[-1:]
            if not periods:
                output.append(unavailable(value.name, "FINANCIAL_COMPONENT_HISTORY_UNAVAILABLE"))
                continue
            observed = min(datetime.combine(day(p.metadata["period_end"]), time(), timezone.utc) for p in periods)
            available = max(utc(p.metadata["available_at"]) for p in periods)
            output.append(channel_evidence(value.name, value.as_dict(), observed, available, h.source,
                                           coverage=analysis.score.confidence))
        return output
    except (ValueError, TypeError, AttributeError, KeyError):
        return [unavailable(c, "VERIFIED_AS_OF_FINANCIAL_HISTORY_UNAVAILABLE") for c in sorted(BUSINESS)]


def catalyst_evidence(record, now, mode):
    """Reuse accepted independent events, dropping ALL results-derived events.

    The mixed scalar cannot be safely subtracted. Reaggregate its retained
    independent events with the existing catalyst engine, not a new sentiment model.
    """
    from app.analysis.catalyst_engine import CatalystEvent
    from app.analysis.unified_catalyst import SourceBatch, aggregate_catalysts
    raw = record.get("catalyst_evidence") or {}
    meta = raw.get("metadata") or {}
    as_of = utc(meta.get("as_of"))
    if as_of is None or as_of > now:
        return unavailable("CATALYST", "CATALYST_AS_OF_UNVERIFIED")
    retained = set(meta.get("effective_event_ids", ()))
    events = []
    for e in meta.get("input_events", ()):
        m = e.get("metadata") or {}
        if (e.get("event_id") not in retained or e.get("source_channel") != "NSE_ANNOUNCEMENT"
                or m.get("source_channel") == "RESULTS" or m.get("reused_financial_evidence")
                or "RESULT" in str(e.get("event_type", "")).upper()
                or m.get("publication_time_verified") is not True):
            continue
        published = utc(e.get("published_at"))
        available = utc(m.get("first_seen_at") or m.get("observed_at"))
        if not time_valid(published, available, now):
            continue
        events.append(CatalystEvent(**{k: e[k] for k in CatalystEvent.__dataclass_fields__ if k in e}))
    if not events:
        return unavailable("CATALYST", "NO_INDEPENDENT_AS_OF_CATALYST_RESULTS_NOT_REUSED")
    result = aggregate_catalysts((SourceBatch("NSE_ANNOUNCEMENT", tuple(events)),), as_of=now,
                                historical=mode == "HISTORICAL_REPLAY")
    effective_ids = set(result.metadata["effective_event_ids"])
    events = [e for e in events if e.event_id in effective_ids]
    if not events or not result.available:
        return unavailable("CATALYST", "NO_INDEPENDENT_AS_OF_CATALYST")
    observed = min(utc(e.published_at) for e in events)
    available = max(utc(e.metadata.get("first_seen_at") or e.metadata.get("observed_at")) for e in events)
    ids = [e.metadata.get("relationship", {}).get("economic_event_id") or e.event_id for e in events]
    return channel_evidence("CATALYST", result.as_decision_evidence(), observed, available, "UNIFIED_CATALYST",
        historical=all(e.metadata.get("historical_replay_supported") is True for e in events), facts=ids)


def news_evidence(record, now, mode):
    raw = record.get("news_evidence") or {}
    meta = raw.get("metadata") or {}
    at = utc(meta.get("evaluation_time"))
    output = []
    for horizon in ForecastHorizon:
        value = raw.get("horizons", {}).get(horizon.value) or {}
        ids = set(value.get("metadata", {}).get("event_ids", ()))
        reason = None
        times, available_times = [], []
        found = set()
        if at is None or at > now or meta.get("production_suitable") is not True:
            reason = "NEWS_AS_OF_OR_PRODUCTION_PROVENANCE_UNVERIFIED"
        if mode == "HISTORICAL_REPLAY" and meta.get("mode") != mode:
            reason = "HISTORICAL_NEWS_UNSUPPORTED"
        for row in meta.get("items", ()):
            item = row.get("item") or {}
            eligible_ids = {c.get("economic_event_id") for c in row.get("claims", ()) if c.get("included_as_evidence") is True}
            claims = [c for c in item.get("claims", ()) if c.get("economic_event_id") in ids & eligible_ids]
            if not claims:
                continue
            for c in claims:
                found.add(c["economic_event_id"])
                if c.get("category") == "RESULTS":
                    reason = "RESULTS_NEWS_NOT_REUSED_WITH_FINANCIALS"
            published = utc(item.get("published_at"))
            observed = utc(item.get("first_observed_at"))
            clocks = [utc(item.get(k)) for k in ("published_at", "first_observed_at", "updated_at", "revision_at") if item.get(k)]
            if (item.get("timestamp_trusted") is not True or observed is None or not clocks or any(c is None or c > now for c in clocks)
                    or not time_valid(published, observed, now)
                    or mode == "HISTORICAL_REPLAY" and item.get("historical_version_available") is not True):
                reason = "NEWS_EVENT_TIME_UNVERIFIED"
            else:
                times.append(published)
                available_times.append(max(clocks))
        if not ids or found != ids or not times:
            reason = reason or "NEWS_EVENT_PROVENANCE_INCOMPLETE"
        if reason:
            output.append(unavailable("NEWS", reason, horizon))
        else:
            output.append(channel_evidence("NEWS", value, min(times), max(available_times), "NEWS_ENGINE",
                coverage=value.get("metadata", {}).get("coverage_confidence_cap", 0.),
                historical=mode == "HISTORICAL_REPLAY", horizon=horizon, facts=ids))
    return output


def volatility_from_scan_item(item, now, mode):
    """Reuse the scan's already acquired bars; no provider call or ATR-as-sigma."""
    from app.technical_v2.bars import BarContract, eligible_bars
    try:
        config = dict(item["technical_options"]["bar_contract"])
        config["evaluation_time"] = now
        if config.get("interval") != "1d":
            return None
        if mode == "HISTORICAL_REPLAY":
            config["mode"] = "STRICT_REPLAY"
        bars = eligible_bars(item["stock_data"], BarContract(**config)).tail(FULL_HISTORY_RETURNS + 1)
        closes = list(bars.Close)
        if len(closes) < 21 or not all(finite(float(v), .000000001, 1e15) for v in closes):
            return None
        returns = [log(b / a) for a, b in zip(closes, closes[1:])]
        return ForecastVolatility(stdev(returns), len(returns), utc(bars.bar_close_at.iloc[-1]),
            utc(bars.available_at.max()), str(bars.attrs.get("provider", "SCAN_BARS")),
            bars.attrs.get("availability_basis") == "OBSERVED_VERSIONED")
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def build_forecast_inputs(record, *, evaluation_time, mode="LIVE", history=None, volatility=None, price_context=None):
    now = utc(evaluation_time)
    if now is None:
        raise ValueError("Explicit aware evaluation_time required")
    technical = record.get("technical_v2") or {}
    channels = (record.get("decision_engine") or {}).get("channels") or {}
    family = technical.get("families", {}).get("TREND_STRUCTURE", {})
    window = family.get("source_window") or ()
    observed = utc(window[-1]) if len(window) == 2 else None
    available, computed = utc(technical.get("available_at")), utc(technical.get("as_of"))
    if computed is None or computed > now or (available and available > computed):
        observed = available = None
    historical = technical.get("provenance", {}).get("availability_basis") == "OBSERVED_VERSIONED"
    evidence = []
    for name in ("TECHNICAL", "MARKET_RS", "SECTOR_RS"):
        value = channels.get(name) or {}
        coverage = (technical.get("technical_score", {}).get("coverage", 0.) if name == "TECHNICAL"
                    else rs_coverage(record, technical, name, value))
        entry = channel_evidence(name, value, observed, available, "TECHNICAL_V2", coverage=coverage, historical=historical)
        if name == "SECTOR_RS":
            classification = record.get("sector_classification") or {}
            co, ca = utc(classification.get("observed_at")), utc(classification.get("available_at"))
            if (classification.get("sector_id", "UNKNOWN") == "UNKNOWN" or not time_valid(co, ca, now)
                    or not classification.get("source")):
                entry = unavailable(name, "SECTOR_CLASSIFICATION_UNVERIFIED_OR_UNKNOWN")
            elif available is not None:
                entry = replace(entry, available_at=max(available, ca))
        evidence.append(entry)
    evidence.extend(financial_evidence(history, record.get("symbol", ""), now, mode))
    valuation = record.get("valuation") or {}
    v = record.get("valuation_evidence") or {}
    va = utc(valuation.get("evaluation_time"))
    vo = utc(valuation.get("price_as_of"))
    ve = channel_evidence("VALUATION", v, vo, va, "VALUATION_V1", coverage=valuation.get("coverage", 0.))
    if valuation.get("decision_eligible") is not True or v.get("available") is not True:
        ve = unavailable("VALUATION", "VALUATION_NOT_DIRECTIONALLY_ELIGIBLE")
    evidence.append(ve)
    # Optional malformed channels fail individually, not by invalidating technical.
    try:
        evidence.append(catalyst_evidence(record, now, mode))
    except (ValueError, TypeError, KeyError, AttributeError):
        evidence.append(unavailable("CATALYST", "CATALYST_PROVENANCE_INVALID"))
    try:
        evidence.extend(news_evidence(record, now, mode))
    except (ValueError, TypeError, KeyError, AttributeError):
        evidence.append(unavailable("NEWS", "NEWS_PROVENANCE_INVALID"))
    regime = ForecastRegime(technical.get("context", {}).get("market", {}).get("state", "UNAVAILABLE"),
                           observed, available, "TECHNICAL_V2_MARKET_CONTEXT", historical)
    risk = channels.get("RISK") or {}
    plan = record.get("trade_plan") or {}
    context = {"execution_state": record.get("decision_state"), "veto": risk.get("veto") is True,
        "risk_state": risk.get("state", "UNKNOWN"), "trade_plan_status": plan.get("status"),
        "observed_at": observed, "available_at": available, "historical_supported": historical,
        "risk_adjusted": risk.get("veto") is True and time_valid(observed, available, now)
            and (mode != "HISTORICAL_REPLAY" or historical), "role": "CONFIDENCE_AND_INVALIDATION_ONLY"}
    levels = {k: plan[k] for k in ("entry_price", "stop_price", "structural_invalidation", "target1", "target2", "target3")
              if finite(plan.get(k), .000000001, 1e15)}
    context["execution_plan_levels"] = levels
    context["levels_role"] = "EXECUTION_PLAN_NOT_FORECAST_TARGETS"
    if levels.get("entry_price") and levels.get("stop_price"):
        context["execution_stop_distance_pct"] = 100 * (levels["entry_price"] - levels["stop_price"]) / levels["entry_price"]
    warnings = ("ANNUAL_FALLBACK_VALUATION_LOWER_RELIABILITY",) if valuation.get("metrics", {}).get("pe", {}).get("basis") == "ANNUAL_REPORTED_FALLBACK" else ()
    versions = {"technical": technical.get("engine_version"),
        "decision": (record.get("decision_engine") or {}).get("model_version"),
        "valuation": valuation.get("engine_version"),
        "catalyst": (record.get("catalyst_evidence") or {}).get("metadata", {}).get("unified_version"),
        "news": (record.get("news_evidence") or {}).get("metadata", {}).get("policy_version")}
    reference = {}
    try:
        from app.valuation.integration import reference_from_record
        from app.valuation.inputs import valid_price
        price = valid_price(reference_from_record(record, now, price_context), now, VALUATION_INPUT_POLICY)
        reference = {"value": price.value, "as_of": price.as_of, "available_at": price.available_at,
                     "source": price.source, "currency": price.currency}
    except (ValueError, TypeError, KeyError, AttributeError):
        warnings += ("FORECAST_REFERENCE_PRICE_UNAVAILABLE",)
    return ForecastInputs(record.get("symbol", ""), now, tuple(evidence), mode, volatility, regime, context, versions, warnings, reference)
