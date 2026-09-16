from app.fundamentals.growth_engine import build_growth_metrics
from app.fundamentals.models import (
    FinancialPeriod,
    FundamentalHistory,
)


def test_growth_engine_detects_growth_and_acceleration():

    annual = (
        FinancialPeriod("FY21", revenue=100, pat=10, eps=2),
        FinancialPeriod("FY22", revenue=110, pat=11, eps=2.2),
        FinancialPeriod("FY23", revenue=125, pat=13, eps=2.6),
        FinancialPeriod("FY24", revenue=145, pat=16, eps=3.2),
        FinancialPeriod("FY25", revenue=175, pat=21, eps=4.2),
        FinancialPeriod("FY26", revenue=225, pat=30, eps=6.0),
    )

    quarterly = (
        FinancialPeriod("Q1 FY26", revenue=40, pat=4, eps=0.8),
        FinancialPeriod("Q2 FY26", revenue=45, pat=5, eps=1.0),
        FinancialPeriod("Q3 FY26", revenue=50, pat=6, eps=1.2),
        FinancialPeriod("Q4 FY26", revenue=55, pat=7, eps=1.4),
        FinancialPeriod("Q1 FY27", revenue=70, pat=10, eps=2.0),
    )

    history = FundamentalHistory(
        symbol="TEST",
        annual=annual,
        quarterly=quarterly,
    )

    result = build_growth_metrics(history)

    assert result.revenue_1y_growth is not None
    assert result.revenue_2y_cagr is not None
    assert result.revenue_3y_cagr is not None
    assert result.revenue_5y_cagr is not None

    assert result.pat_1y_growth is not None
    assert result.eps_1y_growth is not None

    assert result.quarterly_revenue_qoq is not None
    assert result.quarterly_revenue_yoy is not None

    assert result.revenue_trend in {
        "RAPIDLY_IMPROVING",
        "IMPROVING",
        "HEALTHY_GROWTH",
    }

    assert result.acceleration in {
        "ACCELERATING",
        "STRONG_ACCELERATION",
    }


def test_growth_engine_handles_missing_history():

    history = FundamentalHistory(
        symbol="TEST",
        annual=(
            FinancialPeriod("FY26", revenue=100),
        ),
    )

    result = build_growth_metrics(history)

    assert result.revenue_1y_growth is None
    assert result.revenue_5y_cagr is None