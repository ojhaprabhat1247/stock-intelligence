from dataclasses import asdict
from math import isnan
import pytest
from app.forecasting.calibration import heuristic_prior
from app.forecasting.models import ForecastDistribution


@pytest.mark.parametrize("confidence", [0., 1., 10., 25., 50., 75., 100.])
def test_prior_bounded_normalized_monotone_and_symmetric_over_full_score_grid(confidence):
    values = [heuristic_prior(score / 10, confidence) for score in range(1001)]
    for value in values:
        ps = list(asdict(value).values())
        assert all(0 <= p <= 1 for p in ps)
        assert sum(ps) == pytest.approx(1.)
    assert all(a.upside_probability <= b.upside_probability + 1e-14 for a, b in zip(values, values[1:]))
    assert all(a.downside_probability >= b.downside_probability - 1e-14 for a, b in zip(values, values[1:]))
    for a, b in zip(values, reversed(values)):
        assert a.upside_probability == pytest.approx(b.downside_probability)
        assert a.neutral_probability == pytest.approx(b.neutral_probability)


@pytest.mark.parametrize("score", [0., 20., 40., 50., 60., 80., 100.])
def test_confidence_shrink_and_neutral_prior(score):
    low, high = heuristic_prior(score, 10), heuristic_prior(score, 100)
    assert low.neutral_probability >= high.neutral_probability
    if score > 50:
        assert low.upside_probability < high.upside_probability
    elif score < 50:
        assert low.downside_probability < high.downside_probability
    assert heuristic_prior(score, 0) == ForecastDistribution(.2, .6, 1 - .2 - .6)
    assert heuristic_prior(score, 50) == heuristic_prior(score, 50)


def test_neutral_score_is_neutral_dominant_and_score_is_not_probability():
    p = heuristic_prior(50, 100)
    assert p.neutral_probability > p.upside_probability == pytest.approx(p.downside_probability)
    assert heuristic_prior(70, 100).upside_probability != .7


@pytest.mark.parametrize("value", [-1., 101., float("nan"), float("inf")])
def test_invalid_math_input_rejected(value):
    with pytest.raises(ValueError):
        heuristic_prior(value, 50)
    with pytest.raises(ValueError):
        heuristic_prior(50, value)


@pytest.mark.parametrize("values", [(1., 1., 1.), (-.1, .5, .6), (float("nan"), .5, .5)])
def test_distribution_contract_rejects_invalid_values(values):
    with pytest.raises(ValueError):
        ForecastDistribution(*values)
