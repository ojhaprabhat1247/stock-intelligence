"""Read-only binding of frozen forecasts and existing matured ForwardOutcome labels."""
from collections import Counter
from dataclasses import dataclass
import json
from math import isclose, isfinite

from app.backtesting.labels import expected_sessions, realized_class
from app.backtesting.metrics import _probabilities
from app.backtesting.models import ForwardOutcome, ReplaySnapshot, assert_feature_only, canonical, digest, utc
from app.backtesting.policy import LABEL_POLICY
from app.technical_v2.bars import session_bounds


def _pit_sector(source, at):
    value = source.get("sector_classification", {})
    try:
        if (value.get("historical_verified") is True and value.get("source")
                and value.get("version") and value.get("symbol") == source["symbol"]
                and utc(value["observed_at"]) <= utc(value["available_at"]) <= at
                and utc(value["valid_from"]) <= at < utc(value["valid_until"])
                and value.get("scheme")
                and value.get("sector_id") not in (None, "UNKNOWN", "UNAVAILABLE")):
            # Preserve scheme identity; different taxonomies must never be pooled.
            return value["scheme"] + ":" + value["sector_id"]
    except (KeyError, ValueError, TypeError):
        pass
    return None


def _pit_regime(source, forecast, at):
    # Replay freezes the regime consumed by Forecast V1 in confidence_components.
    # Its bar endpoints and strict vintage checks establish availability at t.
    endpoint = source.get("market_data_endpoint", {}).get("stock", {})
    try:
        if utc(endpoint["last_completed_at"]) <= utc(endpoint["last_available_at"]) <= at:
            state = forecast.get("confidence_components", {}).get("regime")
            return state if state and state != "UNAVAILABLE" else None
    except (KeyError, ValueError, TypeError):
        pass
    return None


@dataclass(frozen=True)
class ForecastEvaluationDataset:
    rows_json: str
    exclusions_json: str
    identity_json: str

    def rows(self):
        return json.loads(self.rows_json)

    @property
    def fingerprint(self):
        return digest({"rows": json.loads(self.rows_json), "exclusions": json.loads(self.exclusions_json),
                       "identity": json.loads(self.identity_json)})


def build_dataset(snapshots, labels, *, as_of, label_policy=LABEL_POLICY, source_identity=None):
    """Malformed joins raise; absent/immature/unverified observations remain auditable exclusions.

    Trust model is the same explicit archive attestation as strict replay. This
    function does not certify provider claims or generate forecasts/forward prices.
    """
    as_of = utc(as_of)
    assert_feature_only(source_identity or {})
    snapshots, labels = tuple(snapshots), tuple(labels)
    by_id, events = {}, set()
    for snapshot in snapshots:
        if not isinstance(snapshot, ReplaySnapshot):
            raise TypeError("Frozen ReplaySnapshot required")
        source = snapshot.payload()
        event = (source["symbol"], utc(source["evaluation_time"]))
        if snapshot.snapshot_id in by_id or event in events:
            raise ValueError("Duplicate frozen forecast event")
        by_id[snapshot.snapshot_id] = source
        events.add(event)
    horizons = {h.name: h for h in label_policy.horizons}
    joined, exclusions, rows = set(), [], []
    for label in labels:
        if not isinstance(label, ForwardOutcome) or label.snapshot_id not in by_id:
            raise ValueError("Label must reference frozen forecast")
        source = by_id[label.snapshot_id]
        at = utc(source["evaluation_time"])
        if (label.symbol != source["symbol"] or utc(label.evaluation_time) != at
                or label.policy_version != label_policy.version or label.horizon not in horizons):
            raise ValueError("Forecast/label identity or policy mismatch")
        key = (label.snapshot_id, label.horizon)
        if key in joined:
            raise ValueError("Duplicate forecast/label join")
        joined.add(key)
        exclusion = {"snapshot_id": label.snapshot_id, "symbol": label.symbol,
                     "evaluation_time": at, "horizon": label.horizon}

        def exclude(reason):
            exclusions.append({**exclusion, "reason": reason})

        if at > as_of:
            exclude("FORECAST_AFTER_AS_OF")
            continue
        if label.status != "AVAILABLE":
            exclude(label.reason or "LABEL_UNAVAILABLE")
            continue
        horizon = horizons[label.horizon]
        label_sources = json.loads(label.source_versions_json)
        assert_feature_only(label_sources)
        if label.sessions != horizon.sessions or label.end_at is None or label.label_available_at is None:
            raise ValueError("Complete horizon maturity metadata required")
        end, available = utc(label.end_at), utc(label.label_available_at)
        if not at < end <= available:
            raise ValueError("Forecast/label time ordering violated")
        if end > as_of or available > as_of:
            exclude("HORIZON_NOT_MATURE_AS_OF")
            continue
        # Check the exact required exchange session close, not elapsed calendar days.
        dates = expected_sessions(at, end, source.get("exchange", "NSE"), horizon.sessions + 1)
        if (len(dates) != horizon.sessions
                or utc(session_bounds(dates[-1], source.get("exchange", "NSE"))[1]) != end):
            raise ValueError("Label does not end at required forward horizon")
        versions = source.get("input_source_versions", {})
        stock = versions.get("stock", {})
        if stock.get("revision_status") != "VERIFIED_ARCHIVED_VERSIONS":
            exclude("HISTORICAL_BAR_VERSIONS_UNVERIFIED")
            continue
        if not source.get("reference", {}).get("comparable_prices_verified"):
            exclude("PRICE_BASIS_COMPARABILITY_UNVERIFIED")
            continue
        forecast_root = source["forecast"]
        forecast = forecast_root.get(label.horizon, {})
        if (forecast_root.get("mode") != "HISTORICAL_REPLAY"
                or utc(forecast_root.get("evaluation_time")) != at
                or forecast_root.get("symbol") != label.symbol):
            raise ValueError("Forecast source/time identity mismatch")
        version = forecast_root.get("engine_version")
        if not version or not forecast_root.get("policy_version"):
            raise ValueError("Versioned forecast required")
        probabilities = forecast.get("probability_estimate")
        if probabilities is not None and forecast.get("calibration_status") != "HEURISTIC_PRIOR":
            exclude("FORECAST_KIND_NOT_HEURISTIC_PRIOR")
            continue
        contract = forecast.get("evaluation_contract", {})
        if contract.get("label_eligible") is not True:
            exclude("FORECAST_TARGET_CONTRACT_UNAVAILABLE")
            continue
        band = contract.get("neutral_band_pct")
        if (contract.get("forward_sessions") != horizon.sessions
                or contract.get("outcome") != "SIMPLE_CLOSE_TO_CLOSE_RETURN"
                or not isinstance(band, (tuple, list)) or len(band) != 2
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v) for v in band)
                or not -100 < band[0] < 0 < band[1]):
            raise ValueError("Invalid frozen forecast target contract")
        prediction = {"probabilities": probabilities}
        outcome = json.loads(canonical(label))
        values = _probabilities({"prediction": prediction, "outcome": outcome})
        if values is None:
            exclude("FORECAST_PROBABILITY_UNAVAILABLE")
            continue
        if (label.forward_return is None or not isfinite(label.forward_return)
                or realized_class(label.forward_return, horizon.threshold) != label.realized_class):
            raise ValueError("Label class/return mismatch")
        for value in (label.benchmark_forward_return, label.excess_return):
            if value is not None and not isfinite(value):
                raise ValueError("Invalid label return")
        if label.benchmark_forward_return is None:
            if label.excess_return is not None:
                raise ValueError("Excess return without benchmark")
        elif (label.excess_return is None or not isclose(label.excess_return,
                label.forward_return - label.benchmark_forward_return, abs_tol=1e-10)):
            raise ValueError("Label excess return mismatch")
        expected_hit = label.realized_class == "UPSIDE"
        if label_policy.winner_requires_nonnegative_excess:
            expected_hit = expected_hit and label.excess_return >= 0 if label.excess_return is not None else None
        if label.hit is not expected_hit:
            raise ValueError("Winner label/policy mismatch")
        for field in ("confidence", "coverage"):
            value = forecast.get(field)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or not 0 <= value <= 100:
                raise ValueError("Invalid forecast confidence/coverage")
            prediction[field] = value
        discovery = source["discovery"]
        discovery_state = None
        try:
            if (discovery.get("symbol") == label.symbol and utc(discovery["evaluation_time"]) == at):
                discovery_state = discovery.get("state")
        except (KeyError, ValueError, TypeError):
            pass
        prediction.update(forecast_version=version, forecast_policy_version=forecast_root["policy_version"],
            forecast_source=forecast_root["mode"], calibration_status=forecast.get("calibration_status"),
            regime=_pit_regime(source, forecast, at), sector=_pit_sector(source, at),
            discovery_state=discovery_state)
        # Existing fixed-threshold discovery labels are preserved verbatim. The
        # probability event is instead the band frozen by Forecast V1 at t.
        forecast_class = "UPSIDE" if label.forward_return * 100 > band[1] else (
            "DOWNSIDE" if label.forward_return * 100 < band[0] else "NEUTRAL")
        rows.append({**exclusion, "prediction": prediction, "outcome": outcome,
            "forecast_target_class": forecast_class, "forecast_target_neutral_band_pct": band})
    for snapshot_id, source in by_id.items():
        for horizon in horizons:
            if (snapshot_id, horizon) not in joined:
                exclusions.append({"snapshot_id": snapshot_id, "symbol": source["symbol"],
                    "evaluation_time": source["evaluation_time"], "horizon": horizon, "reason": "LABEL_MISSING"})
    identity = {"as_of": as_of, "label_policy": label_policy,
        "probability_target_policy": "frozen-forecast-band-v1.0-strict-outside-inclusive-neutral",
        "snapshot_ids": sorted(by_id), "labels_fingerprint": digest(sorted((json.loads(canonical(l)) for l in labels), key=canonical)),
        "source_identity": source_identity or {}, "weighting": "UNWEIGHTED_ONE_FORECAST_PER_EVENT_HORIZON"}
    return ForecastEvaluationDataset(canonical(sorted(rows, key=canonical)), canonical(sorted(exclusions, key=canonical)), canonical(identity))


def exclusion_counts(dataset):
    return dict(sorted(Counter(e["reason"] for e in json.loads(dataset.exclusions_json)).items()))
