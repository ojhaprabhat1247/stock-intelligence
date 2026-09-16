from app.fundamentals.cashflow_engine import build_cashflow_metrics
from app.fundamentals.models import (
    FinancialPeriod,
    FundamentalHistory,
)


def test_cashflow_engine_detects_healthy_cashflow():

    annual = (
        FinancialPeriod(
            "FY21",
            revenue=100,
            pat=10,
            cfo=8,
            capex=3,
        ),
        FinancialPeriod(
            "FY22",
            revenue=120,
            pat=12,
            cfo=11,
            capex=4,
        ),
        FinancialPeriod(
            "FY23",
            revenue=145,
            pat=15,
            cfo=15,
            capex=5,
        ),
        FinancialPeriod(
            "FY24",
            revenue=175,
            pat=19,
            cfo=21,
            capex=6,
        ),
        FinancialPeriod(
            "FY25",
            revenue=215,
            pat=25,
            cfo=29,
            capex=7,
        ),
        FinancialPeriod(
            "FY26",
            revenue=270,
            pat=32,
            cfo=40,
            capex=9,
        ),
    )

    history = FundamentalHistory(
        symbol="TEST",
        annual=annual,
    )

    result = build_cashflow_metrics(history)

    assert result.cfo == 40
    assert result.free_cash_flow == 31

    assert result.cfo_1y_growth is not None
    assert result.cfo_2y_cagr is not None
    assert result.cfo_3y_cagr is not None
    assert result.cfo_5y_cagr is not None

    assert result.cfo_trend == "IMPROVING"
    assert result.fcf_trend == "IMPROVING"

    assert result.profit_quality in {
        "STRONG",
        "ACCEPTABLE",
    }


def test_cashflow_engine_detects_weak_profit_quality():

    annual = (
        FinancialPeriod(
            "FY25",
            revenue=100,
            pat=20,
            cfo=15,
            capex=5,
        ),
        FinancialPeriod(
            "FY26",
            revenue=130,
            pat=30,
            cfo=-5,
            capex=10,
        ),
    )

    history = FundamentalHistory(
        symbol="TEST",
        annual=annual,
    )

    result = build_cashflow_metrics(history)

    assert result.cfo < 0
    assert result.free_cash_flow < 0
    assert result.profit_quality == "WEAK"
    assert len(result.warnings) > 0