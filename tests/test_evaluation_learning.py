import pytest
from app.evaluation.learning import (
    FailedPrediction,
    MissedWinner,
    EarlyExitDiagnostic,
    CalibrationGap,
    FailurePattern,
    VerifiedFact,
    EvaluationHypothesis,
    ExperimentGovernance,
    EvaluationExperiment,
    diagnose_prediction_outcomes,
    mine_failure_patterns,
    synthesize_epistemic_boundary,
    design_reproducible_experiment,
    run_learning_analysis,
)
from app.evaluation.policy import EvaluationPolicy

@pytest.fixture(autouse=True)
def calendar(monkeypatch):
    monkeypatch.setattr("app.technical_v2.bars.is_trading_day", lambda d, e: d.weekday() < 5)
    monkeypatch.setattr("app.technical_v2.bars.get_special_session", lambda d, e: None)
    monkeypatch.setattr("app.backtesting.labels.is_trading_day", lambda d, e: d.weekday() < 5)


def make_row(
    symbol="INFY",
    horizon="short_term",
    upside_p=0.7,
    realized_class="DOWNSIDE",
    forward_return=-0.05,
    excess_return=None,
    mfe=0.01,
    mae=-0.06,
    regime="HIGH_VOLATILITY",
    sector="Technology",
    eval_time="2026-09-01T15:30:00+00:00",
    snap_id="snap1",
):
    if excess_return is None:
        excess_return = forward_return - 0.01 if forward_return is not None else None

    return {
        "snapshot_id": snap_id,
        "symbol": symbol,
        "evaluation_time": eval_time,
        "horizon": horizon,
        "forecast_target_class": realized_class,
        "prediction": {
            "probabilities": {
                "upside_probability": upside_p,
                "neutral_probability": (1.0 - upside_p) / 2,
                "downside_probability": (1.0 - upside_p) / 2,
            },
            "confidence": 80.0,
            "coverage": 95.0,
            "regime": regime,
            "sector": sector,
        },
        "outcome": {
            "realized_class": realized_class,
            "forward_return": forward_return,
            "excess_return": excess_return,
            "mfe": mfe,
            "mae": mae,
            "max_drawdown": -0.07,
            "time_to_threshold": None,
        },
    }


def test_diagnose_prediction_outcomes_identifies_failures_misses_early_exits():
    # 1. Failed prediction: High upside probability (0.75) but outcome is DOWNSIDE
    row_fail = make_row(upside_p=0.75, realized_class="DOWNSIDE", forward_return=-0.08)

    # 2. Missed winner: Low upside probability (0.3) but realized is UPSIDE
    row_miss = make_row(
        symbol="TCS",
        upside_p=0.3,
        realized_class="UPSIDE",
        forward_return=0.12,
        excess_return=0.08,
        mfe=0.14,
        mae=-0.01,
    )

    # 3. Early exit: Favorable excursion (+0.08) but hit severe adverse excursion (-0.06) first
    row_early = make_row(
        symbol="RELIANCE",
        upside_p=0.6,
        realized_class="UPSIDE",
        forward_return=0.07,
        excess_return=0.04,
        mfe=0.09,
        mae=-0.06,
    )

    rows = [row_fail, row_miss, row_early]
    diag = diagnose_prediction_outcomes(rows, bullish_threshold=0.5, stop_mae_threshold=-0.05)

    assert diag["failed_prediction_count"] == 1
    assert diag["failed_predictions"][0].symbol == "INFY"
    assert diag["failed_predictions"][0].failure_type == "OVERCONFIDENT_BULLISH_DOWNSIDE"

    assert diag["missed_winner_count"] == 1
    assert diag["missed_winners"][0].symbol == "TCS"
    assert diag["missed_winners"][0].realized_class == "UPSIDE"

    assert diag["early_exit_count"] >= 1
    early_symbols = [e.symbol for e in diag["early_exits"]]
    assert "RELIANCE" in early_symbols


def test_mine_failure_patterns_calculates_concentration_and_relative_risk():
    rows = []
    # 10 Tech in High Volatility, 8 fail (realized DOWNSIDE, negative return)
    for i in range(10):
        failed = i < 8
        rows.append(
            make_row(
                symbol=f"TECH_{i}",
                regime="HIGH_VOLATILITY",
                sector="Technology",
                upside_p=0.7,
                realized_class="DOWNSIDE" if failed else "UPSIDE",
                forward_return=-0.05 if failed else 0.10,
                excess_return=-0.06 if failed else 0.08,
            )
        )
    # 10 Energy in Low Volatility, 2 fail
    for i in range(10):
        failed = i < 2
        rows.append(
            make_row(
                symbol=f"ENERGY_{i}",
                regime="LOW_VOLATILITY",
                sector="Energy",
                upside_p=0.7,
                realized_class="DOWNSIDE" if failed else "UPSIDE",
                forward_return=-0.05 if failed else 0.10,
                excess_return=-0.06 if failed else 0.08,
            )
        )

    diag = diagnose_prediction_outcomes(rows)
    patterns = mine_failure_patterns(diag["failed_predictions"], rows)

    assert len(patterns) > 0
    # High volatility regime should have highest relative risk
    regime_patterns = [p for p in patterns if p.dimension == "regime"]
    high_vol = next(p for p in regime_patterns if p.dimension_value == "HIGH_VOLATILITY")
    low_vol = next(p for p in regime_patterns if p.dimension_value == "LOW_VOLATILITY")
    assert high_vol.relative_risk > 1.0
    assert high_vol.relative_risk > low_vol.relative_risk


def test_epistemic_boundary_strictly_separates_facts_from_hypotheses():
    fact = VerifiedFact(
        fact_id="fact123",
        fact_type="EMPIRICAL_TEST",
        title="Verified empirical observation",
        metrics={"failure_rate": 0.25},
        sample_count=100,
        temporal_range=("2026-01-01", "2026-06-01"),
        evidence_fingerprint="fp123",
    )
    assert fact.verified is True
    assert fact.immutable is True

    # Cannot instantiate unverified fact
    with pytest.raises(ValueError, match="VerifiedFact must be empirically verified"):
        VerifiedFact(
            fact_id="fact456",
            fact_type="EMPIRICAL_TEST",
            title="Unverified claim",
            metrics={},
            sample_count=10,
            temporal_range=("2026-01-01", "2026-06-01"),
            evidence_fingerprint="fp123",
            verified=False,
        )

    # Hypotheses must be labeled as unverified hypotheses only
    hyp = EvaluationHypothesis(
        hypothesis_id="hyp123",
        grounded_fact_ids=("fact123",),
        target_dimension="regime",
        statement="Scaling threshold by regime will reduce drawdown",
        rationale="Regime relative risk is 2.0x",
        suggested_action="Test threshold +0.1 in HIGH_VOLATILITY",
        confidence=0.7,
    )
    assert hyp.verified is False
    assert hyp.status == "HYPOTHESIS_ONLY"

    # Cannot claim hypothesis is verified
    with pytest.raises(ValueError, match="cannot claim verified status"):
        EvaluationHypothesis(
            hypothesis_id="hyp456",
            grounded_fact_ids=("fact123",),
            target_dimension="regime",
            statement="Scaling threshold",
            rationale="Rationale",
            suggested_action="Action",
            confidence=0.7,
            verified=True,
        )


def test_governance_rules_strictly_prevent_auto_deploy_and_risk_limit_bypass():
    gov = ExperimentGovernance()
    assert gov.production_authority is False
    assert gov.requires_manual_approval is True
    assert gov.auto_deploy_permitted is False
    assert gov.bypasses_risk_limits is False

    # Forbidden: production authority
    with pytest.raises(ValueError, match="never have production authority"):
        ExperimentGovernance(production_authority=True)

    # Forbidden: auto deploy
    with pytest.raises(ValueError, match="strictly forbidden"):
        ExperimentGovernance(auto_deploy_permitted=True)

    # Forbidden: bypassing risk limits
    with pytest.raises(ValueError, match="never bypass risk limits"):
        ExperimentGovernance(bypasses_risk_limits=True)


def test_design_reproducible_experiment_is_deterministic_and_governed():
    hyp = EvaluationHypothesis(
        hypothesis_id="hyp_test",
        grounded_fact_ids=("fact1",),
        target_dimension="threshold",
        statement="Raise threshold to 0.6",
        rationale="Excess failures below 0.6",
        suggested_action="Set threshold=0.6",
        confidence=0.8,
    )
    exp1 = design_reproducible_experiment(hyp, "policy_v1", {"threshold": 0.6})
    exp2 = design_reproducible_experiment(hyp, "policy_v1", {"threshold": 0.6})

    assert exp1.experiment_id == exp2.experiment_id
    assert exp1.governance.production_authority is False
    assert exp1.governance.approval_status == "PENDING_MANUAL_REVIEW"


def test_run_learning_analysis_end_to_end():
    rows = []
    for i in range(10):
        failed = i < 3
        rows.append(
            make_row(
                symbol=f"S_{i}",
                upside_p=0.75,
                realized_class="DOWNSIDE" if failed else "UPSIDE",
                forward_return=-0.04 if failed else 0.08,
                excess_return=-0.05 if failed else 0.06,
            )
        )
    result = run_learning_analysis(rows)

    assert result["status"] == "ANALYZED"
    assert result["sample_count"] == 10
    assert result["failed_prediction_count"] == 3
    assert len(result["verified_facts"]) > 0
    assert len(result["hypotheses"]) > 0
    assert len(result["candidate_experiments"]) > 0
    # Verify candidate experiment has governance intact
    for exp in result["candidate_experiments"]:
        assert exp["governance"]["production_authority"] is False
        assert exp["governance"]["requires_manual_approval"] is True


def test_learning_analysis_integrates_with_dataset():
    from tests.test_forecast_evaluation_calibration import observation, dataset

    obs = [observation(i, actual="DOWNSIDE" if i < 5 else "UPSIDE", probability=0.8 if i < 5 else 0.75) for i in range(15)]
    ds = dataset(obs)
    rows = ds.rows()
    assert len(rows) == 15

    analysis = run_learning_analysis(rows, evidence_fingerprint=ds.fingerprint)
    assert analysis["status"] == "ANALYZED"
    assert analysis["sample_count"] == 15
    assert analysis["failed_prediction_count"] == 5
    assert len(analysis["verified_facts"]) >= 1
    assert len(analysis["hypotheses"]) >= 1
    assert len(analysis["candidate_experiments"]) >= 1
