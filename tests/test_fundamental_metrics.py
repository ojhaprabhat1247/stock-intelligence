
import pytest

from app.fundamentals.metrics import (
    cagr,
    cfo_to_pat,
    debt_to_equity,
    free_cash_flow,
    interest_coverage,
    margin,
    net_debt,
    percentage_growth,
)


def test_percentage_growth():
    assert percentage_growth(100, 120) == pytest.approx(20.0)


def test_percentage_growth_negative():
    assert percentage_growth(100, 80) == pytest.approx(-20.0)


def test_percentage_growth_zero_base():
    assert percentage_growth(0, 100) is None


def test_cagr():
    result = cagr(100, 144, 2)
    assert result == pytest.approx(20.0)


def test_margin():
    assert margin(20, 100) == pytest.approx(20.0)


def test_debt_to_equity():
    assert debt_to_equity(50, 100) == pytest.approx(0.5)


def test_net_debt():
    assert net_debt(100, 30) == pytest.approx(70.0)


def test_interest_coverage():
    assert interest_coverage(100, 20) == pytest.approx(5.0)


def test_free_cash_flow():
    assert free_cash_flow(150, 50) == pytest.approx(100.0)


def test_cfo_to_pat():
    assert cfo_to_pat(120, 100) == pytest.approx(1.2)