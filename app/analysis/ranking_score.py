def calculate_ranking_score(
    technical_state: dict,
    opportunity_state: dict,
    trade_plan: dict,
) -> dict:

    technical_quality = technical_state.get(
        "quality"
    )

    technical_bias = technical_state.get(
        "bias"
    )

    opportunity = opportunity_state.get(
        "opportunity"
    )

    leader_score = float(
        opportunity_state.get(
            "leader_score",
            0,
        )
    )

    conflict = bool(
        opportunity_state.get(
            "conflict",
            False,
        )
    )

    risk_status = trade_plan.get(
        "status"
    )

    # -------------------------
    # Hard safety gates
    # -------------------------

    if risk_status != "VALID":
        return {
            "score": 0.0,
            "classification": "REJECT",
            "reason": "RISK_REJECTED",
        }

    if conflict or opportunity == "REJECT":
        return {
            "score": 0.0,
            "classification": "REJECT",
            "reason": "OPPORTUNITY_CONFLICT",
        }

    # -------------------------
    # 1. Leadership
    # Maximum: 40 points
    # -------------------------

    leader_score = max(
        0.0,
        min(leader_score, 100.0),
    )

    leader_points = (
        leader_score * 0.40
    )

    # -------------------------
    # 2. Technical quality
    # Maximum: 25 points
    # -------------------------

    technical_quality_points = {
        "STRONG": 25.0,
        "MODERATE": 17.0,
        "WEAK": 7.0,
    }.get(
        technical_quality,
        0.0,
    )

    # -------------------------
    # 3. Opportunity state
    # Maximum: 20 points
    # -------------------------

    opportunity_points = {
        "HIGH": 20.0,
        "MODERATE": 15.0,
        "WATCHLIST": 7.0,
        "LOW": 0.0,
    }.get(
        opportunity,
        0.0,
    )

    # -------------------------
    # 4. Risk / Reward
    # Maximum: 10 points
    # -------------------------

    rr1 = float(
        trade_plan.get(
            "rr1",
            0.0,
        )
    )

    if rr1 >= 3.0:
        rr_points = 10.0

    elif rr1 >= 2.5:
        rr_points = 8.0

    elif rr1 >= 2.0:
        rr_points = 6.0

    elif rr1 >= 1.5:
        rr_points = 3.0

    else:
        rr_points = 0.0

    # -------------------------
    # 5. Stop efficiency
    # Maximum: 5 points
    # -------------------------

    stop_percent = float(
        trade_plan.get(
            "stop_percent",
            100.0,
        )
    )

    if stop_percent <= 3.0:
        stop_points = 5.0

    elif stop_percent <= 5.0:
        stop_points = 4.0

    elif stop_percent <= 6.5:
        stop_points = 2.0

    else:
        stop_points = 1.0

    # -------------------------
    # Final score
    # -------------------------

    score = (
        leader_points
        + technical_quality_points
        + opportunity_points
        + rr_points
        + stop_points
    )

    score = round(
        max(
            0.0,
            min(score, 100.0),
        ),
        2,
    )

    # -------------------------
    # Classification
    # -------------------------

    if (
        score >= 80
        and technical_bias == "BULLISH"
        and opportunity == "HIGH"
    ):
        classification = "TOP_TIER"

    elif (
        score >= 65
        and technical_bias == "BULLISH"
    ):
        classification = "STRONG"

    elif score >= 50:
        classification = "WATCHLIST"

    else:
        classification = "LOW"

    return {
        "score": score,
        "classification": classification,
        "reason": None,

        "leader_points": round(
            leader_points,
            2,
        ),

        "technical_points": (
            technical_quality_points
        ),

        "opportunity_points": (
            opportunity_points
        ),

        "rr_points": rr_points,

        "stop_points": stop_points,

        "leader_score": leader_score,
        "technical_quality": technical_quality,
        "technical_bias": technical_bias,
        "opportunity": opportunity,
        "rr1": rr1,
        "stop_percent": stop_percent,
    }