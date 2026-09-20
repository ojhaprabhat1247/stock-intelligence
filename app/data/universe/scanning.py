"""Bounded acquisition controls for one broad-market scan."""
from dataclasses import asdict, replace
from time import sleep

from app.technical_v2.bars import BarContract, eligible_bars
from app.analysis.sector_rotation import analyze_sector_rotation, RotationResult
from app.analysis.sector_rotation.outputs import rotation_output


class RunBenchmarkCache(dict):
    """A failed benchmark is also cached for this scan, never across scans."""
    cache_failures = True


class BroadScanContext:
    def __init__(self, configs, classifications, controls, evaluation_time, *, sleep_fn=sleep,
                 instrument_master=None):
        self.configs = configs
        self.classifications = classifications
        self.controls = controls
        self.evaluation_time = evaluation_time
        self.sleep = sleep_fn
        self.benchmark_cache = RunBenchmarkCache()
        self.provider_instances = {}
        if instrument_master is not None:
            from app.data.providers.angel_one import AngelOneProvider
            self.provider_instances["ANGEL_ONE"] = AngelOneProvider(instrument_master=instrument_master)
        self.rotations = {
            value.sector_id: RotationResult(value.sector_id, "UNAVAILABLE", evaluation_time.isoformat(),
                                            reason="BENCHMARK_NOT_FETCHED")
            for value in classifications.values() if value.sector_id != "UNKNOWN"
        }
        self._evaluated = set()
        self.failed_symbols = []
        self.request_count = 0

    def before_symbol(self, index):
        if index:
            self.sleep(self.controls.symbol_pause_seconds)
            if index % self.controls.batch_size == 0:
                self.sleep(self.controls.batch_pause_seconds)

    def before_request(self):
        self.request_count += 1
        self.sleep(self.controls.request_pause_seconds)

    def record_failure(self, symbol, error, *, phase):
        if phase not in {"ACQUISITION", "VALIDATION"}:
            raise ValueError("Unsupported scan failure phase")
        # Provider exceptions may contain credentials or raw responses.
        self.failed_symbols.append({"symbol": symbol, "error_type": type(error).__name__, "phase": phase})

    def validate_and_capture(self, item):
        contract = BarContract(**item["technical_options"]["bar_contract"])
        bars = eligible_bars(item["stock_data"], contract)
        if len(bars) < self.controls.min_usable_history:
            raise ValueError(f"INSUFFICIENT_USABLE_HISTORY: {len(bars)} completed bars; "
                             f"need {self.controls.min_usable_history}")
        classification = self.classifications[item["symbol"]]
        sector_id = classification.sector_id
        if sector_id != "UNKNOWN" and sector_id not in self._evaluated:
            self.rotations[sector_id] = analyze_sector_rotation(
                sector_id, item.get("sector_data"), item.get("market_data"), contract)
            result = self.rotations[sector_id]
            self.rotations[sector_id] = replace(result, benchmark_metadata={
                **result.benchmark_metadata, "sector_benchmark": classification.benchmark,
                "market_benchmark": self.configs[item["symbol"]]["market_benchmark"]})
            self._evaluated.add(sector_id)

    def decorate(self, records):
        for record in records:
            classification = self.classifications.get(record["symbol"])
            if classification is not None:
                record["sector_classification"] = classification.as_dict()
                rotation = self.rotations.get(classification.sector_id)
                if rotation is not None:
                    record["sector_rotation"] = asdict(rotation)

    def output(self):
        return rotation_output(self.rotations.values())
