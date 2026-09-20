"""Dynamic NSE universe -> existing verified scan pipeline.

Use run_market_scan for the unchanged explicit/fixed-symbol interface. This
entry point bounds a current broad scan and never substitutes today's universe
for historical membership.
"""
from dataclasses import asdict
from datetime import datetime, timezone
from math import isfinite
from time import sleep

from app.data.universe import ScanControls, UniverseService
from app.data.universe.filters import select_symbols
from app.data.universe.models import UNIVERSE_POLICY_VERSION, utc_time
from app.data.universe.sectors import ConfiguredSectorProvider, SectorClassification
from app.data.universe.scanning import BroadScanContext


def run_broad_market_scan(capital, risk_percent, *, universe_service=None, controls=None,
                          sector_provider=None, current_time=None, evaluation_mode="LIVE",
                          sleep_fn=sleep, **scan_kwargs):
    from app.analysis.market_scan_runner import run_market_scan
    from app.data.providers.angel_one import _ANGEL_INDEX_MAPPINGS
    if evaluation_mode not in {"LIVE", "HISTORICAL_REPLAY"}:
        raise ValueError("Unsupported broad scan mode")
    if evaluation_mode == "HISTORICAL_REPLAY" and current_time is None:
        raise ValueError("Historical scan requires current_time")
    if scan_kwargs.get("technical_version", "V2") != "V2":
        raise ValueError("Dynamic universe requires Technical V2 optional-benchmark support")
    if scan_kwargs.get("interval", "1d") != "1d":
        raise ValueError("Broad-market V1 supports daily scans only")
    if scan_kwargs.get("deep_attachments"):
        raise ValueError("Deep attachment downloads require the existing explicit single-stock path")
    if any(key in scan_kwargs for key in ("symbols", "scan_context")):
        raise ValueError("Broad scan owns symbol selection and scan context")
    if not all(isfinite(float(value)) and float(value) > 0 for value in (capital, risk_percent)):
        raise ValueError("Capital and risk_percent must be finite and positive")
    controls = controls or ScanControls()
    service = universe_service or UniverseService()
    # Let current retrieval complete before fixing the scan's observation clock.
    snapshot = service.load(mode=evaluation_mode, evaluation_time=current_time,
                            exclude_etfs=controls.exclude_etfs)
    now = utc_time(current_time or datetime.now(timezone.utc))
    selected, selection = select_symbols(snapshot.instruments, controls)
    classifier = sector_provider or ConfiguredSectorProvider()
    classifications, configs, classification_errors = {}, {}, {}
    for item in selected:
        try:
            classification = classifier.classify(item.symbol, evaluation_time=now, mode=evaluation_mode)
            if (not isinstance(classification, SectorClassification) or classification.symbol != item.symbol
                    or not isinstance(classification.sector_id, str) or not classification.sector_id.strip()
                    or (classification.benchmark is not None and not isinstance(classification.benchmark, str))
                    or not isfinite(classification.confidence) or not 0 <= classification.confidence <= 100):
                raise ValueError("Invalid sector classification contract")
            if classification.sector_id != "UNKNOWN":
                if (utc_time(classification.available_at) > now
                        or utc_time(classification.observed_at) > utc_time(classification.available_at)):
                    raise ValueError("Sector classification not available as of scan")
            if classification.benchmark not in _ANGEL_INDEX_MAPPINGS:
                # Keep explicit sector identity, but unsupported benchmark is absent.
                from dataclasses import replace
                classification = replace(classification, benchmark=None)
        except Exception as error:
            classification_errors[item.symbol] = type(error).__name__
            classification = SectorClassification(item.symbol)
        classifications[item.symbol] = classification
        configs[item.symbol] = dict(symbol=item.symbol, exchange="NSE", sector=classification.sector_id,
                                     market_benchmark="^NSEI", sector_benchmark=classification.benchmark)
    context = BroadScanContext(configs, classifications, controls, now, sleep_fn=sleep_fn,
        instrument_master=getattr(getattr(service, "provider", None), "master", None))
    output = run_market_scan([item.symbol for item in selected], capital, risk_percent,
        current_time=now, evaluation_mode=evaluation_mode, scan_context=context, **scan_kwargs)
    mapped = sum(value.sector_id != "UNKNOWN" for value in classifications.values())
    acquisition_failures = [f for f in context.failed_symbols if f["phase"] == "ACQUISITION"]
    validation_failures = [f for f in context.failed_symbols if f["phase"] == "VALIDATION"]
    output["universe_metadata"] = {
        "status": snapshot.status, "universe_source": snapshot.source,
        "universe_version": snapshot.version, "policy_version": UNIVERSE_POLICY_VERSION,
        "universe_size": len(snapshot.instruments), "provider_input_count": snapshot.input_count,
        "selected_count": len(selected), "eligible_count": output["analyzed_count"],
        "requested_count": len(selected), "failed_count": output["blocked_count"],
        "acquisition_failed_count": len(acquisition_failures),
        "validation_failed_count": len(validation_failures),
        "acquisition_failures": acquisition_failures,
        "validation_failures": validation_failures,
        "failed_symbols": context.failed_symbols,
        "execution_rejected_count": output["rejected_count"],
        "rejected_count": sum(snapshot.rejected_reasons.values()),
        "universe_rejected_reasons": dict(snapshot.rejected_reasons),
        "market_data_blocked_count": output["blocked_count"],
        "universe_as_of": snapshot.observed_at.isoformat() if snapshot.observed_at else None,
        "available_at": snapshot.available_at.isoformat() if snapshot.available_at else None,
        "point_in_time_status": snapshot.point_in_time_status,
        "sector_coverage": mapped / len(selected) * 100 if selected else 0.0,
        "sector_mapped_count": mapped, "sector_classification_errors": classification_errors,
        "sector_benchmark_mapped_count": sum(c.benchmark is not None for c in classifications.values()),
        "acquisition_request_count": context.request_count,
        "market_data_providers": sorted(context.provider_instances),
        "liquidity_eligibility": "UNAVAILABLE_NO_AUTHORITATIVE_CLASSIFIER",
        "warnings": list(snapshot.warnings), "controls": asdict(controls), **selection,
    }
    output["sector_rotation"] = context.output()
    return output
