"""Explicit research policy; counts describe observations, not independent trials."""
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class EvaluationPolicy:
    version: str = "forecast-evaluation-v1.0"
    bins: int = 10
    min_samples: int = 100
    low_sample_floor: int = 20
    bucket_min_samples: int = 20
    thresholds: tuple[float, ...] = (.5, .6, .8)
    log_loss_floor: float = 1e-15
    calibrator_min_samples: int = 200
    calibrator_min_class_samples: int = 20
    platt_l2: float = .01

    def __post_init__(self):
        object.__setattr__(self, "thresholds", tuple(self.thresholds))
        for name in ("bins", "min_samples", "low_sample_floor", "bucket_min_samples",
                     "calibrator_min_samples", "calibrator_min_class_samples"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError("Positive integer sample/bin policy required")
        if self.low_sample_floor > self.min_samples or not self.version:
            raise ValueError("Invalid sample policy")
        if (not self.thresholds or len(set(self.thresholds)) != len(self.thresholds)
                or any(isinstance(t, bool) or not isfinite(t) or not 0 <= t <= 1 for t in self.thresholds)
                or not isfinite(self.log_loss_floor) or not 0 < self.log_loss_floor < .5
                or not isfinite(self.platt_l2) or self.platt_l2 <= 0):
            raise ValueError("Invalid numerical policy")

    def sample_state(self, count):
        if count < self.low_sample_floor:
            return "INSUFFICIENT"
        return "LOW_SAMPLE" if count < self.min_samples else "SUFFICIENT"
