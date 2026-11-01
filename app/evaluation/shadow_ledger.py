"""Paper & Shadow Testing Prediction Ledger and Outcome Resolution Engine.

Enforces Phase 6 of the investment intelligence lifecycle:
  Backtest -> Out-of-Sample -> Walk-Forward -> Paper/Shadow Testing -> Manual Approval

Core guarantees:
1. Immutable Prediction Ledger: Predictions generated during shadow/paper runs are
   frozen at time T into an append-only, content-addressed ledger before forward prices exist.
2. Leakage-Free Outcome Resolution: Predictions remain PENDING_MATURITY until the exact
   exchange session horizon elapses. Realized returns and classes are resolved against
   the verified market archive only after maturity.
3. Continuous Tracking: Tracks hit rates, Brier scores, log-loss, calibration drift,
   early exits, and repeated failure symbols over time.
4. Governance Feedback Loop: If shadow performance degrades or calibration drifts,
   issues an explicit ADVISE_GOVERNANCE_REVOCATION recommendation to trigger rollback.
5. Zero Production Mutation: No production strategies, broker orders, or weights are modified.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean
from typing import Any

from app.backtesting.models import canonical, digest, utc
from app.backtesting.policy import LABEL_POLICY
from app.data.calendar_service import is_trading_day
from app.historical_data.market_archive import MarketArchive
from .metrics import binary_metrics, confusion
from .policy import EvaluationPolicy


# ---------------------------------------------------------------------------
# Calendar & Horizon Helpers
# ---------------------------------------------------------------------------
def compute_maturity_session(
    anchor_session: date,
    sessions_required: int,
    exchange: str = "NSE",
) -> date:
    """Walk forward trading days on the official exchange calendar to find maturity session."""
    d = anchor_session + timedelta(days=1)
    trading_days: list[date] = []
    while len(trading_days) < sessions_required:
        if is_trading_day(d, exchange):
            trading_days.append(d)
        d += timedelta(days=1)
    return trading_days[-1]


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ShadowPrediction:
    prediction_id: str
    symbol: str
    evaluation_time: str
    horizon: str
    sessions: int
    model_version: str
    probabilities: dict[str, float]
    confidence: float
    anchor_price: float
    anchor_session: str
    expected_maturity_session: str
    status: str = "PENDING_MATURITY"
    regime: str | None = None
    sector: str | None = None
    experiment_id: str | None = None
    recorded_at: str | None = None
    signature: str = ""

    def __post_init__(self):
        if not self.symbol:
            raise ValueError("Symbol required")
        if not self.horizon:
            raise ValueError("Horizon required")
        if self.anchor_price <= 0:
            raise ValueError("Positive anchor price required")


@dataclass(frozen=True)
class ShadowOutcome:
    outcome_id: str
    prediction_id: str
    symbol: str
    evaluation_time: str
    horizon: str
    resolution_time: str
    maturity_session: str
    anchor_price: float
    final_price: float | None
    forward_return: float | None
    benchmark_return: float | None
    excess_return: float | None
    realized_class: str
    predicted_upside_prob: float
    hit: bool | None
    is_failure: bool
    resolution_status: str


@dataclass(frozen=True)
class RepeatedFailureSymbol:
    symbol: str
    failure_count: int
    total_evaluations: int
    failure_rate: float
    latest_failure_session: str


@dataclass(frozen=True)
class ShadowPerformanceReport:
    schema: str
    generated_at: str
    total_predictions: int
    pending_count: int
    resolved_count: int
    failed_predictions_count: int
    hit_count: int
    hit_rate: float | None
    brier_score: float | None
    log_loss: float | None
    ece: float | None
    mean_predicted: float | None
    observed_win_rate: float | None
    calibration_drift_detected: bool
    repeated_failures: list[dict[str, Any]]
    governance_recommendation: str
    advisory_notes: list[str]


# ---------------------------------------------------------------------------
# Prediction Ledger Manager
# ---------------------------------------------------------------------------
class ShadowPredictionLedger:
    """Manages append-only immutable prediction and outcome ledgers."""

    def __init__(self, ledger_dir: Path | str):
        self.directory = Path(ledger_dir).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.predictions_file = self.directory / "predictions.jsonl"
        self.outcomes_file = self.directory / "resolved_outcomes.jsonl"

    def predictions(self) -> list[ShadowPrediction]:
        """Read all frozen predictions in chronological order."""
        if not self.predictions_file.exists():
            return []
        items = []
        for line in self.predictions_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            data = json.loads(line)
            items.append(ShadowPrediction(**data))
        return items

    def outcomes(self) -> list[ShadowOutcome]:
        """Read all resolved outcomes in chronological order."""
        if not self.outcomes_file.exists():
            return []
        items = []
        for line in self.outcomes_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            data = json.loads(line)
            items.append(ShadowOutcome(**data))
        return items

    def record_prediction(
        self,
        *,
        symbol: str,
        evaluation_time: str,
        horizon: str,
        model_version: str,
        probabilities: dict[str, float],
        confidence: float,
        anchor_price: float,
        anchor_session: str,
        regime: str | None = None,
        sector: str | None = None,
        experiment_id: str | None = None,
        recorded_at: str | None = None,
        exchange: str = "NSE",
    ) -> ShadowPrediction:
        """Register and freeze an immutable prediction at time T."""
        horizon_obj = next(
            (h for h in LABEL_POLICY.horizons if h.name == horizon),
            None,
        )
        sessions_req = horizon_obj.sessions if horizon_obj else 20

        d_anchor = date.fromisoformat(anchor_session)
        maturity_session = compute_maturity_session(d_anchor, sessions_req, exchange=exchange)

        rec_time = recorded_at or datetime.now(timezone.utc).isoformat()

        core_payload = {
            "symbol": symbol.strip().upper(),
            "evaluation_time": evaluation_time,
            "horizon": horizon,
            "sessions": sessions_req,
            "model_version": model_version,
            "probabilities": probabilities,
            "confidence": confidence,
            "anchor_price": anchor_price,
            "anchor_session": anchor_session,
            "expected_maturity_session": maturity_session.isoformat(),
            "regime": regime,
            "sector": sector,
            "experiment_id": experiment_id,
        }
        sig = digest(core_payload)
        pred_id = f"PRED-{sig[:16]}"

        pred = ShadowPrediction(
            prediction_id=pred_id,
            symbol=symbol.strip().upper(),
            evaluation_time=evaluation_time,
            horizon=horizon,
            sessions=sessions_req,
            model_version=model_version,
            probabilities=probabilities,
            confidence=confidence,
            anchor_price=anchor_price,
            anchor_session=anchor_session,
            expected_maturity_session=maturity_session.isoformat(),
            status="PENDING_MATURITY",
            regime=regime,
            sector=sector,
            experiment_id=experiment_id,
            recorded_at=rec_time,
            signature=sig,
        )

        # Idempotency check: avoid logging identical predictions twice
        existing = [p for p in self.predictions() if p.prediction_id == pred_id]
        if not existing:
            line = canonical(asdict(pred)) + "\n"
            with self.predictions_file.open("a", encoding="utf-8", newline="\n") as f:
                f.write(line)

        return pred

    def resolve_pending(
        self,
        market_archive: MarketArchive,
        *,
        as_of_date: str | date,
        benchmark_symbol: str = "^NSEI",
        bullish_threshold: float = 0.5,
        target_horizon_threshold: float = 0.05,
    ) -> list[ShadowOutcome]:
        """Resolve all matured pending predictions against the market archive."""
        d_as_of = date.fromisoformat(as_of_date) if isinstance(as_of_date, str) else as_of_date
        all_preds = self.predictions()
        resolved_ids = {o.prediction_id for o in self.outcomes()}

        newly_resolved: list[ShadowOutcome] = []
        now_iso = datetime.now(timezone.utc).isoformat()

        for pred in all_preds:
            if pred.prediction_id in resolved_ids:
                continue

            mat_date = date.fromisoformat(pred.expected_maturity_session)
            if d_as_of < mat_date:
                # Forward horizon not mature yet
                continue

            # Load final price from archive
            symbol_bars = market_archive.versions(pred.symbol)
            mat_bars = [b for b in symbol_bars if b.event_date() == pred.expected_maturity_session]

            if not mat_bars:
                # Missing bar at maturity session
                outcome = ShadowOutcome(
                    outcome_id=f"OUT-{pred.prediction_id[5:]}",
                    prediction_id=pred.prediction_id,
                    symbol=pred.symbol,
                    evaluation_time=pred.evaluation_time,
                    horizon=pred.horizon,
                    resolution_time=now_iso,
                    maturity_session=pred.expected_maturity_session,
                    anchor_price=pred.anchor_price,
                    final_price=None,
                    forward_return=None,
                    benchmark_return=None,
                    excess_return=None,
                    realized_class="FAILED",
                    predicted_upside_prob=pred.probabilities.get("upside_probability", 0.0),
                    hit=None,
                    is_failure=False,
                    resolution_status="DATA_UNAVAILABLE_MISSING_MATURITY_BAR",
                )
            else:
                final_price = mat_bars[-1].close
                fwd_ret = (final_price - pred.anchor_price) / pred.anchor_price

                # Benchmark return if available
                bench_bars = market_archive.versions(benchmark_symbol)
                bench_start = [b for b in bench_bars if b.event_date() == pred.anchor_session]
                bench_end = [b for b in bench_bars if b.event_date() == pred.expected_maturity_session]

                bench_ret = None
                excess_ret = None
                if bench_start and bench_end and bench_start[-1].close > 0:
                    bench_ret = (bench_end[-1].close - bench_start[-1].close) / bench_start[-1].close
                    excess_ret = fwd_ret - bench_ret

                # Realized class
                if fwd_ret >= target_horizon_threshold:
                    realized_cls = "UPSIDE"
                elif fwd_ret <= -target_horizon_threshold:
                    realized_cls = "DOWNSIDE"
                else:
                    realized_cls = "NEUTRAL"

                upside_p = pred.probabilities.get("upside_probability", 0.0)
                hit = (realized_cls == "UPSIDE") and (excess_ret is None or excess_ret >= 0)

                # Failure criteria: overconfident upside but realized downside or negative excess
                is_fail = (upside_p >= bullish_threshold) and (realized_cls == "DOWNSIDE" or (excess_ret is not None and excess_ret < 0))

                outcome = ShadowOutcome(
                    outcome_id=f"OUT-{pred.prediction_id[5:]}",
                    prediction_id=pred.prediction_id,
                    symbol=pred.symbol,
                    evaluation_time=pred.evaluation_time,
                    horizon=pred.horizon,
                    resolution_time=now_iso,
                    maturity_session=pred.expected_maturity_session,
                    anchor_price=pred.anchor_price,
                    final_price=final_price,
                    forward_return=fwd_ret,
                    benchmark_return=bench_ret,
                    excess_return=excess_ret,
                    realized_class=realized_cls,
                    predicted_upside_prob=upside_p,
                    hit=hit,
                    is_failure=is_fail,
                    resolution_status="RESOLVED_SUCCESS",
                )

            newly_resolved.append(outcome)
            # Append outcome to ledger
            line = canonical(asdict(outcome)) + "\n"
            with self.outcomes_file.open("a", encoding="utf-8", newline="\n") as f:
                f.write(line)

        return newly_resolved

    def evaluate_performance(
        self,
        *,
        policy: EvaluationPolicy = EvaluationPolicy(),
        drift_window_size: int = 20,
    ) -> ShadowPerformanceReport:
        """Analyze all resolved shadow outcomes and check for drift/repeated failures."""
        preds = self.predictions()
        outs = self.outcomes()

        total_preds = len(preds)
        resolved_count = len(outs)
        pending_count = total_preds - resolved_count

        valid_outs = [o for o in outs if o.resolution_status == "RESOLVED_SUCCESS"]
        failed_count = sum(1 for o in valid_outs if o.is_failure)
        hit_count = sum(1 for o in valid_outs if o.hit is True)

        hit_rate = hit_count / len(valid_outs) if valid_outs else None

        # Binary metrics & calibration
        probs = [o.predicted_upside_prob for o in valid_outs]
        targets = [int(o.realized_class == "UPSIDE") for o in valid_outs]

        b_metrics = binary_metrics(probs, targets, policy=policy) if valid_outs else {}
        brier = b_metrics.get("brier_score")
        log_l = b_metrics.get("log_loss")
        ece = b_metrics.get("ece")
        mean_p = float(mean(probs)) if probs else None
        obs_w = float(mean(targets)) if targets else None

        # Repeated failure tracking across symbols
        symbol_fails: dict[str, list[ShadowOutcome]] = {}
        symbol_totals: dict[str, int] = {}
        for o in valid_outs:
            symbol_totals[o.symbol] = symbol_totals.get(o.symbol, 0) + 1
            if o.is_failure:
                symbol_fails.setdefault(o.symbol, []).append(o)

        repeated_failures: list[dict[str, Any]] = []
        for sym, fails in symbol_fails.items():
            if len(fails) > 1:  # Failed more than once
                tot = symbol_totals[sym]
                repeated_failures.append({
                    "symbol": sym,
                    "failure_count": len(fails),
                    "total_evaluations": tot,
                    "failure_rate": round(len(fails) / tot, 4),
                    "latest_failure_session": fails[-1].maturity_session,
                })
        repeated_failures.sort(key=lambda x: -x["failure_count"])

        # Calibration drift detection: compare early half vs late half
        drift_detected = False
        if len(valid_outs) >= drift_window_size * 2:
            early_outs = valid_outs[:drift_window_size]
            late_outs = valid_outs[-drift_window_size:]

            early_gap = abs(mean(o.predicted_upside_prob for o in early_outs) - mean(int(o.realized_class == "UPSIDE") for o in early_outs))
            late_gap = abs(mean(o.predicted_upside_prob for o in late_outs) - mean(int(o.realized_class == "UPSIDE") for o in late_outs))

            if late_gap > early_gap + 0.10:  # Gap widening by > 10%
                drift_detected = True

        # Governance recommendation
        advisories: list[str] = []
        recommendation = "CONTINUE_PAPER_TESTING"

        if len(valid_outs) < policy.low_sample_floor:
            advisories.append("Sample size in shadow testing is currently low; accumulate more resolved sessions.")
        elif drift_detected:
            recommendation = "ADVISE_GOVERNANCE_REVOCATION_PERFORMANCE_DEGRADED"
            advisories.append("Calibration drift detected: observed win rate significantly diverged from predicted probability.")
        elif brier is not None and brier > 0.30:
            recommendation = "ADVISE_GOVERNANCE_REVOCATION_PERFORMANCE_DEGRADED"
            advisories.append(f"Elevated Brier error ({brier:.4f}) in shadow testing exceeds acceptable bounds.")
        elif len(repeated_failures) > 3:
            advisories.append(f"{len(repeated_failures)} symbols exhibit persistent repeated failures; review dimension filters.")
        else:
            advisories.append("Shadow testing results remain stable and within expected error tolerance.")

        now_iso = datetime.now(timezone.utc).isoformat()
        return ShadowPerformanceReport(
            schema="stock-intelligence-shadow-performance-v1.0",
            generated_at=now_iso,
            total_predictions=total_preds,
            pending_count=pending_count,
            resolved_count=resolved_count,
            failed_predictions_count=failed_count,
            hit_count=hit_count,
            hit_rate=hit_rate,
            brier_score=brier,
            log_loss=log_l,
            ece=ece,
            mean_predicted=mean_p,
            observed_win_rate=obs_w,
            calibration_drift_detected=drift_detected,
            repeated_failures=repeated_failures,
            governance_recommendation=recommendation,
            advisory_notes=advisories,
        )
