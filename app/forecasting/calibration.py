"""Future artifact boundary; V1 never claims empirical calibration."""
from datetime import datetime
from math import tanh
from typing import Mapping, Protocol
from .models import ForecastDistribution, ForecastHorizon
from .policy import (PRIOR_SLOPE, NEUTRAL_MASS, DIRECTIONAL_MASS,
                     NEUTRAL_DECAY, DIRECTIONAL_SHIFT)


class ForecastCalibrator(Protocol):
    """Future implementations need versioned labels, as-of training cutoff and
    out-of-sample evaluation. Merely implementing this interface is not proof.
    V1 intentionally has no injectable runtime path to claim CALIBRATED.
    """
    def calibrate(self, *, horizon: ForecastHorizon, raw_score: float,
                  feature_bucket: Mapping, regime: str, as_of: datetime) -> ForecastDistribution: ...


def heuristic_prior(score: float, confidence: float) -> ForecastDistribution:
    if not 0 <= score <= 100 or not 0 <= confidence <= 100:
        raise ValueError("Score/confidence must be bounded and finite")
    u = confidence / 100 * tanh(PRIOR_SLOPE * (score - 50) / 50) / tanh(PRIOR_SLOPE)
    neutral = NEUTRAL_MASS - NEUTRAL_DECAY * abs(u)
    up = DIRECTIONAL_MASS + NEUTRAL_DECAY / 2 * abs(u) + DIRECTIONAL_SHIFT * u
    return ForecastDistribution(up, neutral, 1. - up - neutral)
