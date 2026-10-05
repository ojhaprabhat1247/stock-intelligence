"""Replay knows only ReplayContext. It cannot load archives or outcome prices."""
import json

from app.analysis.decision_engine import apply_decision_engine
from app.analysis.fundamental_evidence import build_fundamental_evidence
from app.discovery.engine import DiscoveryEngine
from app.discovery.evidence import technical_evidence, rs_evidence, business_evidence, capital_evidence, unavailable
from app.discovery.integration import _severe_risk
from app.discovery.models import DiscoveryCandidate, DiscoveryLane, EvidenceFamily
from app.discovery.outputs import result_to_dict
from app.forecasting.integration import apply_forecast
from app.fundamentals.fundamental_engine import analyze_fundamentals
from app.fundamentals.fundamental_service import FundamentalServiceResult
from app.technical_v2.adapter import build_record
from app.technical_v2.bars import BarContract, eligible_bars
from app.valuation.integration import apply_valuation
from .archives import read_frame
from .models import (ReplayContext, ReplaySnapshot, ReplayResult, ReplayFailure, FailurePhase,
                     assert_feature_only, canonical, digest, utc)
from .policy import ENGINE_VERSION, SCHEMA_VERSION


def engine_versions():
    from app.analysis.decision_engine import DECISION_MODEL_VERSION, DECISION_POLICY_VERSION
    from app.discovery.models import DISCOVERY_ENGINE_VERSION, DISCOVERY_POLICY_VERSION, DISCOVERY_SCHEMA_VERSION
    from app.forecasting import policy as forecast
    from app.technical_v2 import models as technical
    from app.valuation import policy as valuation
    return {"replay": ENGINE_VERSION, "schema": SCHEMA_VERSION,
        "technical": [technical.ENGINE_VERSION, technical.POLICY_VERSION],
        "decision": [DECISION_MODEL_VERSION, DECISION_POLICY_VERSION],
        "discovery": [DISCOVERY_ENGINE_VERSION, DISCOVERY_POLICY_VERSION, DISCOVERY_SCHEMA_VERSION],
        "forecast": [forecast.ENGINE_VERSION, forecast.POLICY_VERSION, forecast.SCHEMA_VERSION],
        "valuation": [valuation.ENGINE_VERSION, valuation.POLICY_VERSION, valuation.SCHEMA_VERSION]}


def replay(context):
    if not isinstance(context, ReplayContext):
        raise TypeError("Replay accepts only a prepared ReplayContext")
    now = utc(context.evaluation_time)
    failures = list(context.failures)
    phase = FailurePhase.MARKET_DATA
    try:
        config = json.loads(context.contract_json)
        if config["mode"] != "STRICT_REPLAY" or utc(config["evaluation_time"]) != now:
            raise ValueError("Strict contract/time mismatch")
        provenance = json.loads(context.provenance_json)
        from app.technical_v2 import bars as bar_rules
        for year, calendar in provenance["calendars"].items():
            if digest(bar_rules.get_calendar(config["exchange"], int(year))) != calendar["content_hash"]:
                raise ValueError("Calendar changed after context preparation")
        frames = {}
        for name in ("stock", "market", "sector"):
            payload = getattr(context, name + "_json")
            if payload is None:
                frames[name] = None
                continue
            assert_feature_only(json.loads(payload))
            frame = read_frame(payload)
            # Defensive validation also prevents manually constructed contexts
            # from handing future rows to any production model.
            validated = eligible_bars(frame, BarContract(**{**config, "provider": provenance[name]["source"]}))
            if len(frame) != len(validated) or any(utc(t) > now for t in frame.available_at):
                raise ValueError("Context contains ineligible rows")
            # The production adapter revalidates bars; avoid a pandas index/
            # column name collision on its second eligibility pass.
            validated.index.name = None
            frames[name] = validated
        classification = json.loads(context.sector_classification_json)
        if frames["sector"] is not None:
            if (classification.get("historical_verified") is not True
                    or not utc(classification["observed_at"]) <= utc(classification["available_at"]) <= now
                    or not utc(classification["valid_from"]) <= now < utc(classification["valid_until"])):
                raise ValueError("Unverified sector context")
        config["provider"] = provenance["stock"]["source"]
        phase = FailurePhase.TECHNICAL
        record = build_record(context.symbol, frames["stock"], frames["market"], frames["sector"],
            context.capital, context.risk_percent, "CLOSED", None, {"bar_contract": config})
        record["sector_classification"] = classification
        # A close-based research observation does not establish a historical
        # executable quote. Execution simulation is explicitly absent in V1.
        history, analysis = None, None
        try:
            if context.fundamentals_json:
                from .archives import select_history
                history = select_history(context.fundamentals_json, context.symbol, now)
                if history:
                    analysis = analyze_fundamentals(history)
            service = FundamentalServiceResult(context.symbol, "AVAILABLE" if analysis else "UNAVAILABLE",
                analysis=analysis, history=history, source=history.source if history else None,
                source_timestamp=history.source_timestamp if history else None,
                error=None if history else "ARCHIVED_FUNDAMENTALS_UNAVAILABLE")
            record["fundamental"] = build_fundamental_evidence(service)
        except Exception as error:
            failures.append(ReplayFailure(context.symbol, now, FailurePhase.FUNDAMENTALS, type(error).__name__, False))
            record["fundamental"] = {"status": "UNAVAILABLE", "error": "HISTORICAL_REBUILD_FAILED"}
        phase = FailurePhase.VALUATION
        record = apply_valuation(record, evaluation_time=now, mode="HISTORICAL_REPLAY")
        if any(str(reason).startswith("VALUATION_INPUT_ERROR") for reason in record["valuation"].get("unavailable_reasons", ())):
            failures.append(ReplayFailure(context.symbol, now, FailurePhase.VALUATION, "VALUATION_INPUT_ERROR", False))
        phase = FailurePhase.DECISION
        record = apply_decision_engine(record)
        phase = FailurePhase.FORECAST
        record = apply_forecast(record, evaluation_time=now, mode="HISTORICAL_REPLAY",
            scan_item={"stock_data": frames["stock"], "technical_options": {"bar_contract": config}})
        forecast_warnings = set(record["forecast"].get("warnings", ()))
        for horizon in ("short_term", "medium_term", "long_term"):
            forecast_warnings.update(record["forecast"].get(horizon, {}).get("warnings", ()))
        if any(str(w).startswith("FORECAST_INPUT_ERROR") for w in forecast_warnings):
            failures.append(ReplayFailure(context.symbol, now, FailurePhase.FORECAST, "FORECAST_INPUT_ERROR", False))
        phase = FailurePhase.DISCOVERY
        stock = frames["stock"]
        observed, available = utc(stock.bar_close_at.iloc[-1]), utc(stock.available_at.max())
        evidence = [technical_evidence(record["technical_v2"]["technical_score"], observed_at=observed, available_at=available)]
        for name, family in (("market", EvidenceFamily.MARKET_RS), ("sector", EvidenceFamily.SECTOR_RS)):
            frame = frames[name]
            evidence.append(rs_evidence(record[name + "_rs"], family,
                observed_at=observed, available_at=max(available, utc(frame.available_at.max()))) if frame is not None
                else unavailable(family, "HISTORICAL_BENCHMARK_OR_CLASSIFICATION_UNAVAILABLE"))
        financial_at = history.source_timestamp if history else None
        evidence.extend((business_evidence(record["fundamental"], observed_at=financial_at, available_at=financial_at),
            capital_evidence(analysis, observed_at=financial_at, available_at=financial_at),
            unavailable(EvidenceFamily.CATALYST_SUPPORT, "ARCHIVED_CATALYST_UNAVAILABLE")))
        candidate = DiscoveryCandidate(context.symbol, now, tuple(evidence),
            severe_risk=_severe_risk(record), execution_state=record["decision_state"])
        discovery = {lane.value: result_to_dict(DiscoveryEngine().evaluate(candidate, lane=lane, strict_replay=True))
            for lane in DiscoveryLane}
        endpoints = {name: {"last_completed_at": utc(frame.bar_close_at.iloc[-1]),
            "last_available_at": utc(frame.available_at.max()), "bar_count": len(frame),
            "eligible_hash": provenance[name]["eligible_hash"]} for name, frame in frames.items() if frame is not None}
        technical = {k: v for k, v in record["technical_v2"].items() if k != "lifecycle_checkpoint"}
        unavailable_reasons = {k: v.get("reason") or v.get("reasons") for k, v in record["decision_engine"]["channels"].items()
            if v.get("available") is not True}
        unavailable_reasons.update(valuation=record["valuation"].get("unavailable_reasons"),
            news="ARCHIVED_NEWS_UNAVAILABLE", catalyst="ARCHIVED_CATALYST_UNAVAILABLE")
        warnings = ["RESEARCH_REPLAY_NO_FILL_SIMULATION", "CALENDAR_REVISION_HISTORY_NOT_ARCHIVED",
            "FORECAST_V1_HISTORICAL_BUSINESS_AND_SECTOR_EXCLUSIONS_PRESERVED"]
        if not history:
            warnings.append("HISTORICAL_FUNDAMENTALS_UNAVAILABLE")
        reference = {"price": float(stock.Close.iloc[-1]), "as_of": observed, "available_at": available,
            "price_basis": provenance["stock"]["price_basis"],
            "comparable_prices_verified": provenance["stock"]["comparable_prices_verified"]}
        market = frames["market"]
        market_reference = None
        if market is not None and utc(market.bar_close_at.iloc[-1]) == observed:
            market_reference = {"price": float(market.Close.iloc[-1]), "as_of": observed,
                "price_basis": provenance["market"]["price_basis"],
                "comparable_prices_verified": provenance["market"]["comparable_prices_verified"]}
        payload = {"run_id": context.run_id, "symbol": context.symbol, "evaluation_time": now,
            "mode": "HISTORICAL_REPLAY", "input_source_versions": provenance, "market_data_endpoint": endpoints,
            "fundamental_period_ids": [p.period for p in history.annual + history.quarterly] if history else [],
            "fundamental_revision_ids": [p.metadata["revision_id"] for p in history.annual + history.quarterly] if history else [],
            "fundamental": record["fundamental"], "fundamental_analysis": analysis,
            "decision_state": record["decision_state"], "decision": record["decision_engine"],
            "trade_plan": record["trade_plan"], "technical": technical,
            "discovery": discovery[DiscoveryLane.EMERGING_LEADER.value], "discovery_lanes": discovery,
            "valuation": record["valuation"], "forecast": record["forecast"],
            "risk": record["decision_engine"]["channels"]["RISK"], "sector_classification": classification,
            "universe": json.loads(context.universe_json), "reference": reference, "benchmark_reference": market_reference,
            "exchange": config["exchange"], "interval": config["interval"], "warnings": warnings,
            "replay_failures": failures,
            "unavailable_reasons": unavailable_reasons, "versions": engine_versions(),
            "input_fingerprint": digest({"stock": context.stock_json, "market": context.market_json,
                "sector": context.sector_json, "fundamentals": context.fundamentals_json,
                "classification": context.sector_classification_json, "contract": context.contract_json,
                "capital": context.capital, "risk_percent": context.risk_percent})}
        return ReplayResult(ReplaySnapshot.freeze(payload), tuple(failures))
    except Exception as error:
        failures.append(ReplayFailure(context.symbol, now, phase, type(error).__name__))
        return ReplayResult(None, tuple(failures))
