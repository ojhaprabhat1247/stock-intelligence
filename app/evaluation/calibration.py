"""Immutable, train-only Platt research artifacts. Never install into production."""
from dataclasses import dataclass
from math import log
import numpy as np

from app.backtesting.metrics import PROBABILITY_KEYS
from app.backtesting.models import digest, utc
from app.backtesting.policy import CLASSES
from .policy import EvaluationPolicy
from .temporal import partition


@dataclass(frozen=True)
class CalibrationCandidate:
    status: str
    reason: str | None
    target: str
    horizon: str
    train_count: int
    train_fingerprint: str
    split_identity: str
    fit_available_at: str
    slope: float | None = None
    intercept: float | None = None
    method: str = "PLATT_LOGIT_L2_TRAIN_ONLY"
    research_only: bool = True
    production_authority: bool = False
    clipping_floor: float = 1e-15
    l2: float = .01

    def predict(self, probabilities):
        if self.status != "FITTED_RESEARCH_ONLY":
            raise ValueError("Unfitted research candidate")
        values = np.asarray(tuple(probabilities), dtype=float)
        if not np.isfinite(values).all() or ((values < 0) | (values > 1)).any():
            raise ValueError("Invalid probability")
        clipped = np.clip(values, self.clipping_floor, 1 - self.clipping_floor)
        z = self.intercept + self.slope * np.log(clipped / (1 - clipped))
        return tuple(float(p) for p in _sigmoid(z))


def _sigmoid(values):
    return np.exp(-np.logaddexp(0, -values))


def fit_platt(dataset, split, *, horizon, target="UPSIDE", policy=EvaluationPolicy(), frozen_at=None):
    """Only TRAIN labels participate; validation/test are never inspected by optimizer.

    Ridge penalizes slope and intercept. Fixed policy, no hyperparameter search.
    Both classes, varied inputs, convergence, and pre-validation fit time required.
    """
    if target not in CLASSES:
        raise ValueError("Unknown calibration target")
    import json
    if horizon not in {h["name"] for h in json.loads(dataset.identity_json)["label_policy"]["horizons"]}:
        raise ValueError("Unknown calibration horizon")
    groups, _ = partition(dataset.rows(), split)
    rows = [r for r in groups["TRAIN"] if r["horizon"] == horizon]
    cutoff = utc(frozen_at) if frozen_at is not None else split.train.labels_end
    if cutoff is None or cutoff < split.train.labels_end or cutoff >= split.validation.start:
        raise ValueError("Fit cutoff must follow TRAIN maturity and precede VALIDATION")
    if any(utc(r["outcome"]["label_available_at"]) > cutoff for r in rows):
        raise ValueError("Training label not available at fit cutoff")
    base = dict(target=target, horizon=horizon, train_count=len(rows), train_fingerprint=digest(rows),
        split_identity=digest(split), fit_available_at=cutoff.isoformat(),
        clipping_floor=policy.log_loss_floor, l2=policy.platt_l2)
    key = PROBABILITY_KEYS[CLASSES.index(target)]
    ps = np.asarray([r["prediction"]["probabilities"][key] for r in rows], dtype=float)
    ys = np.asarray([int(r["forecast_target_class"] == target) for r in rows], dtype=float)
    if (len(rows) < policy.calibrator_min_samples
            or min(sum(ys), len(ys) - sum(ys)) < policy.calibrator_min_class_samples
            or len(set(ps)) < 3):
        return CalibrationCandidate(status="INSUFFICIENT_DATA", reason="MINIMUM_TRAIN_CLASS_OR_INPUT_SUPPORT", **base)
    ps = np.clip(ps, policy.log_loss_floor, 1 - policy.log_loss_floor)
    x = np.column_stack((np.ones(len(ps)), np.log(ps / (1 - ps))))
    beta = np.array([log(mean_y / (1 - mean_y)) if (mean_y := float(np.mean(ys))) else 0., 0.])
    l2 = policy.platt_l2

    def objective(b):
        z = x @ b
        return float(np.sum(np.logaddexp(0, z) - ys * z) + l2 * (b @ b) / 2)

    converged = False
    for _ in range(100):
        fitted = _sigmoid(x @ beta)
        gradient = x.T @ (fitted - ys) + l2 * beta
        if np.max(np.abs(gradient)) < 1e-7:
            converged = True
            break
        hessian = x.T @ ((fitted * (1 - fitted))[:, None] * x) + l2 * np.eye(2)
        try:
            step = np.linalg.solve(hessian, gradient)
        except np.linalg.LinAlgError:
            break
        scale = 1.
        before = objective(beta)
        for _ in range(40):
            proposed = beta - scale * step
            if objective(proposed) <= before - 1e-4 * scale * float(gradient @ step):
                beta = proposed
                break
            scale *= .5
        else:
            break
    if not converged or not np.isfinite(beta).all():
        return CalibrationCandidate(status="UNAVAILABLE", reason="OPTIMIZATION_DID_NOT_CONVERGE", **base)
    return CalibrationCandidate(status="FITTED_RESEARCH_ONLY", reason=None,
                                intercept=float(beta[0]), slope=float(beta[1]), **base)
