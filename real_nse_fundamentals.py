from app.fundamentals.fundamental_engine import (
    analyze_fundamentals,
)
from app.fundamentals.providers.nse_official import (
    build_official_nse_provider,
)


def main():
    symbol = "RELIANCE"

    print("=" * 70)
    print("REAL NSE FUNDAMENTAL VALIDATION")
    print("=" * 70)

    provider = build_official_nse_provider(
        max_filings=16
    )

    result = provider.get_history(symbol)

    history = result.history

    print()
    print("Symbol :", history.symbol)
    print("Source :", history.source)
    print("Timestamp :", history.source_timestamp)

    print()
    print("ANNUAL")
    print("-" * 70)

    for period in history.annual:
        print(
            period.period,
            "| Revenue:", period.revenue,
            "| PAT:", period.pat,
            "| EPS:", period.eps,
            "| CFO:", period.cfo,
            "| Capex:", period.capex,
            "| Debt:", period.total_debt,
        )

    print()
    print("QUARTERLY")
    print("-" * 70)

    for period in history.quarterly:
        print(
            period.period,
            "| Revenue:", period.revenue,
            "| PAT:", period.pat,
            "| EPS:", period.eps,
        )

    analysis = analyze_fundamentals(history)

    print()
    print("FUNDAMENTAL ANALYSIS")
    print("-" * 70)

    print(
        "Fundamental View :",
        getattr(
            analysis,
            "fundamental_view",
            None,
        ),
    )

    trajectory = getattr(
        analysis,
        "trajectory",
        None,
    )

    if trajectory is not None:
        print(
            "Trajectory       :",
            getattr(
                trajectory,
                "overall",
                None,
            ),
        )

        print(
            "Revenue Trend    :",
            getattr(
                trajectory,
                "revenue",
                None,
            ),
        )

        print(
            "Profit Trend     :",
            getattr(
                trajectory,
                "profit",
                None,
            ),
        )

        print(
            "Cash Flow Trend  :",
            getattr(
                trajectory,
                "cashflow",
                None,
            ),
        )

    score = getattr(
        analysis,
        "score",
        None,
    )

    if score is not None:
        print(
            "Score            :",
            getattr(score, "total_score", None)
        )

        print(
            "Confidence       :",
            getattr(
                score,
                "confidence",
                None,
            ),
        )

    print()
    print("=" * 70)
    print("REAL NSE FUNDAMENTAL VALIDATION: OK")
    print("=" * 70)


if __name__ == "__main__":
    main()