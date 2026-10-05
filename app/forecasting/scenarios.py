"""Volatility-scaled log-return scenarios; never execution targets or quantiles."""
from math import expm1, sqrt
from .models import ForecastScenario
from .policy import HORIZONS, RANGE_NEUTRAL_SIGMA, RANGE_OUTER_SIGMA, MAX_HORIZON_LOG_VOLATILITY


def build_scenarios(horizon, distribution, volatility, invalidation):
    config = HORIZONS[horizon.value]
    result = {"status": "UNAVAILABLE", "reason": "VERIFIED_VOLATILITY_UNAVAILABLE",
              "evaluation_sessions": config["evaluation_sessions"], "is_prediction_interval": False}
    ranges = (None, None, None)
    if volatility is not None:
        sigma = volatility.daily_log_volatility * sqrt(config["evaluation_sessions"])
        if volatility.sample_count < config["range_min_returns"]:
            result["reason"] = "INSUFFICIENT_VOLATILITY_HISTORY_FOR_HORIZON"
        elif sigma <= 0 or sigma > MAX_HORIZON_LOG_VOLATILITY:
            result["reason"] = "UNSTABLE_OR_ZERO_VOLATILITY"
        else:
            b, outer = RANGE_NEUTRAL_SIGMA * sigma, RANGE_OUTER_SIGMA * sigma
            pct = lambda x: 100 * expm1(x)
            ranges = ((pct(b), pct(outer)), (pct(-b), pct(b)), (pct(-outer), pct(-b)))
            result = {"status": "AVAILABLE", "method": "ZERO_DRIFT_LOG_VOLATILITY_SCENARIOS",
                "evaluation_sessions": config["evaluation_sessions"], "daily_log_volatility": volatility.daily_log_volatility,
                "sample_count": volatility.sample_count, "source": volatility.source,
                "observed_at": volatility.observed_at, "available_at": volatility.available_at,
                "neutral_band_pct": ranges[1], "envelope_pct": (pct(-outer), pct(outer)),
                "is_prediction_interval": False, "tail_losses_can_exceed_range": True,
                "assumptions": "CONSTANT_VOLATILITY_SQRT_TIME_ZERO_DRIFT_NOT_CALIBRATED"}
    probabilities = ((distribution.upside_probability, distribution.neutral_probability, distribution.downside_probability)
                     if distribution else (None, None, None))
    theses = ("Positive evidence persists; leadership and business support do not deteriorate.",
              "Evidence stays mixed or price remains inside the volatility-defined neutral band.",
              "Negative evidence persists or supportive structure/business conditions fail.")
    cases = tuple(ForecastScenario(name, weight, direction, interval, thesis, invalidation)
        for name, weight, direction, interval, thesis in zip(("BULL", "BASE", "BEAR"), probabilities,
            ("POSITIVE", "NEUTRAL", "NEGATIVE"), ranges, theses))
    return cases, result
