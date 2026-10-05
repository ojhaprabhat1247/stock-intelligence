"""Versioned evaluation choices, independent of every production scoring policy."""
from dataclasses import dataclass

ENGINE_VERSION = "historical-replay-v1.0"
SCHEMA_VERSION = "backtest-schema-v1.0"


@dataclass(frozen=True)
class HorizonPolicy:
    name: str
    sessions: int
    threshold: float


@dataclass(frozen=True)
class LabelPolicy:
    version: str = "forward-label-research-v1.0"
    horizons: tuple[HorizonPolicy, ...] = (
        HorizonPolicy("short_term", 20, .05),
        HorizonPolicy("medium_term", 63, .10),
        HorizonPolicy("long_term", 252, .20),
    )
    top_k: tuple[int, ...] = (1, 5, 10)
    calibration_bins: int = 10
    log_loss_floor: float = 1e-15
    strong_upside_probability: float = .5
    winner_requires_nonnegative_excess: bool = True

    def __post_init__(self):
        from math import isfinite
        object.__setattr__(self, "horizons", tuple(self.horizons))
        object.__setattr__(self, "top_k", tuple(self.top_k))
        if not self.version or not self.horizons or len({h.name for h in self.horizons}) != len(self.horizons):
            raise ValueError("Unique nonempty label horizons required")
        for h in self.horizons:
            if (h.name not in {"short_term", "medium_term", "long_term"}
                    or type(h.sessions) is not int or h.sessions < 1
                    or not isfinite(h.threshold) or not 0 < h.threshold < 1):
                raise ValueError("Invalid label horizon")
        if (not self.top_k or type(self.calibration_bins) is not int or self.calibration_bins < 1
                or any(type(k) is not int or k < 1 for k in self.top_k)
                or not 0 < self.log_loss_floor < 1 or not 0 < self.strong_upside_probability <= 1):
            raise ValueError("Invalid evaluation policy")


LABEL_POLICY = LabelPolicy()
CLASSES = ("UPSIDE", "NEUTRAL", "DOWNSIDE")
