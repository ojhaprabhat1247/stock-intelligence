"""One-way decoration after Decision; preserve every execution field/bucket."""
from .engine import analyze_forecast
from .inputs import build_forecast_inputs, utc, volatility_from_scan_item
from .models import ForecastInputs
from .outputs import forecast_output, unavailable_output


def apply_forecast(record, *, evaluation_time=None, mode="LIVE", history=None, scan_item=None):
    result = dict(record)
    now = utc(evaluation_time or (record.get("technical_v2") or {}).get("as_of"))
    try:
        volatility = volatility_from_scan_item(scan_item, now, mode) if scan_item and now else None
        inputs = build_forecast_inputs(record, evaluation_time=now, mode=mode, history=history, volatility=volatility,
                                       price_context=(scan_item or {}).get("technical_options"))
        result["forecast"] = forecast_output(inputs, analyze_forecast(inputs))
    except Exception as error:
        # No raw provider exception or fabricated current timestamp in output.
        if now is None:
            result["forecast"] = unavailable_output(record.get("symbol", ""), mode, "FORECAST_EVALUATION_TIME_UNAVAILABLE")
        else:
            inputs = ForecastInputs(str(record.get("symbol") or "UNKNOWN"), now, mode=mode,
                                    warnings=(f"FORECAST_INPUT_ERROR:{type(error).__name__}",))
            result["forecast"] = forecast_output(inputs, analyze_forecast(inputs))
    return result


def apply_forecast_to_records(records, *, evaluation_time=None, mode="LIVE", scan_items=()):
    indexed = {item["symbol"]: item for item in scan_items}
    for record in records:
        history = record.pop("_forecast_v1_history", None)
        record["forecast"] = apply_forecast(record, evaluation_time=evaluation_time, mode=mode,
            history=history, scan_item=indexed.get(record.get("symbol")))["forecast"]
