from math import isfinite

from app.indicators.technical import (
    add_basic_indicators,
)

from app.analysis.technical_state import (
    analyze_technical_state,
)

from app.analysis.relative_strength import (
    analyze_relative_strength,
    calculate_high_proximity,
    calculate_leadership_acceleration,
    calculate_emerging_leader_score,
)

from app.analysis.opportunity_state import (
    analyze_opportunity_state,
)

from app.analysis.risk_engine import (
    calculate_trade_plan,
)

from app.analysis.ranking_score import (
    calculate_ranking_score,
)

from app.analysis.trade_decision import (
    make_trade_decision,
)

from app.analysis.stop_selector import (
    select_long_stop_anchor,
)

from app.data.reference_price import (
    get_reference_price,
)


OPEN_SESSIONS = {
    "OPEN",
    "SPECIAL_OPEN",
}


def _validate_market_session(
    market_session: str,
) -> str:

    if not isinstance(
        market_session,
        str,
    ):
        raise ValueError(
            "Market session must be a string."
        )

    session = (
        market_session
        .strip()
        .upper()
    )

    if not session:
        raise ValueError(
            "Market session cannot be empty."
        )

    return session


def _validate_live_price(
    market_session: str,
    live_price: float | None,
) -> None:

    if market_session not in OPEN_SESSIONS:
        return

    if live_price is None:
        raise ValueError(
            "Live price is required when "
            "market is open. "
            "OPEN MARKET SCAN REQUIRES "
            "A VERIFIED LIVE PRICE."
        )

    try:
        price = float(
            live_price
        )

    except (
        TypeError,
        ValueError,
    ) as error:

        raise ValueError(
            "Live price must be numeric."
        ) from error

    if (
        not isfinite(price)
        or price <= 0
    ):
        raise ValueError(
            "Live price must be a finite "
            "positive number."
        )


def _copy_metadata(
    metadata: dict | None,
) -> dict:

    if metadata is None:
        return {}

    if not isinstance(
        metadata,
        dict,
    ):
        raise ValueError(
            "Audit metadata must be "
            "a dictionary."
        )

    return metadata.copy()


def build_scan_record(
    symbol: str,
    stock_data,
    market_data,
    sector_data,
    capital: float,
    risk_percent: float,
    market_session: str = "CLOSED",
    live_price: float | None = None,
    data_sources: dict | None = None,
    data_timestamps: dict | None = None,
    technical_options: dict | None = None,
) -> dict:

    if technical_options is not None:
        from app.technical_v2.adapter import build_record
        return build_record(symbol,stock_data,market_data,sector_data,capital,risk_percent,
            market_session,live_price,technical_options,data_sources,data_timestamps)

    if not isinstance(
        symbol,
        str,
    ):
        raise ValueError(
            "Symbol must be a string."
        )

    symbol = (
        symbol
        .strip()
        .upper()
    )

    if not symbol:
        raise ValueError(
            "Symbol cannot be empty."
        )

    market_session = (
        _validate_market_session(
            market_session
        )
    )

    _validate_live_price(
        market_session=market_session,
        live_price=live_price,
    )

    sources = _copy_metadata(
        data_sources
    )

    timestamps = _copy_metadata(
        data_timestamps
    )

    # =================================================
    # 1. Indicators
    # =================================================

    stock_with_indicators = (
        add_basic_indicators(
            stock_data
        )
    )

    # =================================================
    # 2. Technical State
    # =================================================

    technical = (
        analyze_technical_state(
            stock_with_indicators
        )
    )

    # =================================================
    # 3. Relative Strength vs Market
    # =================================================

    market_strength = (
        analyze_relative_strength(
            stock_data,
            market_data,
        )
    )

    # =================================================
    # 4. Relative Strength vs Sector
    # =================================================

    sector_strength = (
        analyze_relative_strength(
            stock_data,
            sector_data,
        )
    )

    # =================================================
    # 5. High Proximity
    # =================================================

    high_proximity = (
        calculate_high_proximity(
            stock_data,
            lookback=252,
        )
    )

    # =================================================
    # 6. Leadership Acceleration
    # =================================================

    acceleration = (
        calculate_leadership_acceleration(
            market_strength
        )
    )

    # =================================================
    # 7. Emerging Leader Score
    # =================================================

    leader = (
        calculate_emerging_leader_score(
            market_strength,
            sector_strength,
            high_proximity,
            acceleration,
        )
    )

    # =================================================
    # 8. Opportunity State
    # =================================================

    opportunity = (
        analyze_opportunity_state(
            technical,
            leader,
        )
    )

    # =================================================
    # 9. Reference Price
    # =================================================

    reference_price = (
        get_reference_price(
            daily_data=stock_data,
            market_session=market_session,
            live_price=live_price,
        )
    )

    entry_price = float(
        reference_price[
            "price"
        ]
    )

    if (
        not isfinite(
            entry_price
        )
        or entry_price <= 0
    ):
        raise ValueError(
            "Reference price must be "
            "a finite positive number."
        )

    # =================================================
    # 10. Structure Stop
    # =================================================

    stop_anchor = (
        select_long_stop_anchor(
            entry_price=entry_price,
            technical_state=technical,
        )
    )

    atr = float(
        stock_with_indicators[
            "ATR14"
        ].iloc[-1]
    )

    if (
        not isfinite(atr)
        or atr <= 0
    ):
        raise ValueError(
            "ATR must be a finite "
            "positive number."
        )

    # =================================================
    # 11. Trade Plan
    # =================================================

    if (
        stop_anchor[
            "status"
        ]
        == "VALID"
    ):

        trade_plan = (
            calculate_trade_plan(
                capital=capital,
                risk_percent=risk_percent,
                entry_price=entry_price,
                recent_swing_low=(
                    stop_anchor[
                        "anchor_price"
                    ]
                ),
                atr=atr,
            )
        )

        trade_plan[
            "stop_anchor_source"
        ] = stop_anchor[
            "source"
        ]

    else:

        trade_plan = {
            "status": (
                "WAIT_FOR_STRUCTURE"
            ),

            "reason": (
                stop_anchor[
                    "reason"
                ]
            ),

            "entry_price": (
                entry_price
            ),

            "stop_price": None,

            "target1": None,

            "target2": None,

            "quantity": 0,

            "actual_risk": 0.0,

            "rr1": None,

            "stop_percent": None,

            "stop_anchor_source": None,
        }

    # Never lose the exact reference price
    # used during this evaluation.
    trade_plan[
        "entry_price"
    ] = entry_price

    # =================================================
    # 12. Ranking
    # =================================================

    ranking = (
        calculate_ranking_score(
            technical,
            opportunity,
            trade_plan,
        )
    )

    # =================================================
    # 13. Decision
    # =================================================

    decision = (
        make_trade_decision(
            opportunity,
            trade_plan,
        )
    )

    # =================================================
    # 14. Final Auditable Scan Record
    # =================================================

    return {
        **decision,

        "symbol": symbol,

        "market_session": (
            reference_price[
                "market_session"
            ]
        ),

        "reference_price": (
            reference_price[
                "price"
            ]
        ),

        "reference_price_source": (
            reference_price[
                "source"
            ]
        ),

        "last_close": (
            reference_price[
                "last_close"
            ]
        ),

        "live_price": (
            float(
                live_price
            )
            if live_price is not None
            else None
        ),

        # Exact source provenance.
        "data_sources": (
            sources
        ),

        # Exact source timestamps.
        "data_timestamps": (
            timestamps
        ),

        "ranking_score": (
            ranking[
                "score"
            ]
        ),

        "ranking_classification": (
            ranking[
                "classification"
            ]
        ),

        "leader_score": (
            opportunity[
                "leader_score"
            ]
        ),

        "leader_classification": (
            opportunity[
                "leader_classification"
            ]
        ),

        "technical_bias": (
            technical[
                "bias"
            ]
        ),

        "technical_quality": (
            technical[
                "quality"
            ]
        ),

        "opportunity_state": (
            opportunity[
                "opportunity"
            ]
        ),

        "rr1": (
            trade_plan.get(
                "rr1",
                0.0,
            )
        ),

        "stop_percent": (
            trade_plan.get(
                "stop_percent"
            )
        ),

        "market_rs": (
            market_strength
        ),

        "sector_rs": (
            sector_strength
        ),

        "technical": (
            technical
        ),

        "leader": (
            leader
        ),

        "opportunity": (
            opportunity
        ),

        "trade_plan": (
            trade_plan
        ),

        "ranking": (
            ranking
        ),
    }
