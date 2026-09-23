"""Reuse scan reference price and same-fetch fundamentals before final Decision."""
from .engine import analyze_valuation, empty_metrics
from .inputs import utc
from .models import PriceReference, ValuationAnalysis, ValuationInputs
from .outputs import decision_evidence, valuation_output


def reference_from_record(record, evaluation_time, price_context=None):
    value, source = record.get("reference_price"), record.get("reference_price_source")
    technical = record.get("technical_v2") or {}
    if source == "LIVE_PRICE":
        context = price_context or {}
        if (record.get("market_session") not in {"OPEN", "SPECIAL_OPEN"}
                or context.get("live_quote_verified") is not True or value != record.get("live_price")):
            raise ValueError("VERIFIED_SCAN_LIVE_QUOTE_REQUIRED")
        at = utc(context.get("live_quote_at"))
        if not 0 <= (evaluation_time - at).total_seconds() <= 30:
            raise ValueError("STALE_OR_FUTURE_LIVE_QUOTE")
        return PriceReference(value, at, at, source)
    if source == "LAST_CLOSE":
        if record.get("market_session") in {"OPEN", "SPECIAL_OPEN"} or value != record.get("last_close"):
            raise ValueError("SCAN_REFERENCE_PRICE_MISMATCH")
        family = technical.get("families", {}).get("TREND_STRUCTURE", {})
        window = family.get("source_window")
        if not window or len(window) != 2:
            raise ValueError("COMPLETED_PRICE_TIMESTAMP_UNAVAILABLE")
        return PriceReference(value, utc(window[-1]), utc(technical.get("available_at")), source)
    raise ValueError("SCAN_REFERENCE_PRICE_UNAVAILABLE")


def apply_valuation(record, service_result=None, *, evaluation_time=None, mode="LIVE", price_context=None):
    result = dict(record)
    technical = result.get("technical_v2") or {}
    now = None
    try:
        now = utc(evaluation_time or technical.get("as_of"))
        if mode == "HISTORICAL_REPLAY":
            analysis = analyze_valuation(ValuationInputs(result["symbol"], now, mode=mode))
        else:
            price = reference_from_record(result, now, price_context)
            history = (getattr(service_result, "history", None)
                       if getattr(service_result, "status", None) == "AVAILABLE" else None)
            analysis = analyze_valuation(ValuationInputs(result["symbol"], now, price, history, mode,
                result.get("sector_classification", {}).get("sector_id",
                    (price_context or {}).get("sector_id", "UNKNOWN"))))
    except Exception as error:
        # A malformed enrichment must not terminate this symbol or later stocks.
        # Expose only a stable error class; never raw provider exception text.
        analysis = ValuationAnalysis(result.get("symbol", ""), now, metrics=empty_metrics(),
            unavailable_reasons=(f"VALUATION_INPUT_ERROR:{type(error).__name__}",))
    result["valuation"] = valuation_output(analysis)
    result["valuation_evidence"] = decision_evidence(analysis)
    return result
