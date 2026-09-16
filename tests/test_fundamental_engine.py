from app.fundamentals.fundamental_engine import analyze_fundamentals
from app.fundamentals.models import (
    FinancialPeriod,
    FundamentalHistory,
)


def _strong_history():

    return FundamentalHistory(
        symbol="EMERGING",

        annual=(
            FinancialPeriod(
                "FY21",
                revenue=100,
                ebitda=12,
                ebit=10,
                pat=6,
                eps=1.2,
                total_equity=60,
                total_debt=60,
                cash=5,
                cfo=5,
                capex=3,
                roe=8,
                roce=9,
                interest_expense=5,
            ),
            FinancialPeriod(
                "FY22",
                revenue=115,
                ebitda=15,
                ebit=12,
                pat=8,
                eps=1.6,
                total_equity=65,
                total_debt=58,
                cash=7,
                cfo=7,
                capex=3,
                roe=9,
                roce=10,
                interest_expense=5,
            ),
            FinancialPeriod(
                "FY23",
                revenue=135,
                ebitda=19,
                ebit=16,
                pat=11,
                eps=2.2,
                total_equity=72,
                total_debt=54,
                cash=9,
                cfo=10,
                capex=4,
                roe=10,
                roce=11,
                interest_expense=4,
            ),
            FinancialPeriod(
                "FY24",
                revenue=165,
                ebitda=26,
                ebit=22,
                pat=15,
                eps=3.0,
                total_equity=82,
                total_debt=48,
                cash=12,
                cfo=15,
                capex=5,
                roe=11,
                roce=12,
                interest_expense=4,
            ),
            FinancialPeriod(
                "FY25",
                revenue=205,
                ebitda=36,
                ebit=31,
                pat=22,
                eps=4.4,
                total_equity=96,
                total_debt=40,
                cash=16,
                cfo=24,
                capex=6,
                roe=13,
                roce=14,
                interest_expense=3,
            ),
            FinancialPeriod(
                "FY26",
                revenue=270,
                ebitda=54,
                ebit=47,
                pat=34,
                eps=6.8,
                total_equity=115,
                total_debt=30,
                cash=22,
                cfo=42,
                capex=8,
                roe=16,
                roce=18,
                interest_expense=3,
            ),
        ),

        quarterly=(
            FinancialPeriod(
                "Q1 FY26",
                revenue=50,
                pat=5,
                eps=1.0,
            ),
            FinancialPeriod(
                "Q2 FY26",
                revenue=55,
                pat=6,
                eps=1.2,
            ),
            FinancialPeriod(
                "Q3 FY26",
                revenue=60,
                pat=7,
                eps=1.4,
            ),
            FinancialPeriod(
                "Q4 FY26",
                revenue=65,
                pat=8,
                eps=1.6,
            ),
            FinancialPeriod(
                "Q1 FY27",
                revenue=80,
                pat=12,
                eps=2.4,
            ),
        ),

        source="TEST_PROVIDER",
        source_timestamp="2026-09-17T00:00:00+05:30",
    )


def test_complete_fundamental_analysis():

    result = analyze_fundamentals(
        _strong_history()
    )

    assert result.symbol == "EMERGING"

    assert result.growth.revenue_1y_growth is not None
    assert result.growth.pat_1y_growth is not None
    assert result.growth.eps_1y_growth is not None

    assert result.cashflow.cfo is not None
    assert result.cashflow.free_cash_flow is not None

    assert result.trajectory.overall in {
        "RAPIDLY_IMPROVING",
        "IMPROVING",
        "TURNAROUND",
    }

    assert result.score.total_score > 0

    assert result.fundamental_view in {
        "STRONG",
        "GOOD",
        "MIXED",
    }

    assert result.score.confidence > 0


def test_low_old_quality_does_not_automatically_reject():

    result = analyze_fundamentals(
        _strong_history()
    )

    # Early years have mediocre ROE/ROCE and meaningful debt,
    # but recent business trajectory is strongly improving.
    assert result.trajectory.overall != "DETERIORATING"
    assert result.fundamental_view != "INSUFFICIENT_DATA"


def test_invalid_input_rejected():

    try:
        analyze_fundamentals({})
        assert False

    except TypeError:
        assert True