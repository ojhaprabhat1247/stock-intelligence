def analyze_opportunity_state(
    technical_state: dict,
    leader_state: dict,
) -> dict:

    technical_bias = technical_state["bias"]
    technical_quality = technical_state["quality"]

    leader_score = float(
        leader_state["score"]
    )

    leader_classification = leader_state[
        "classification"
    ]

    conflict = False


    # -------------------------
    # Conflict detection
    # -------------------------

    if (
        technical_bias == "BEARISH"
        and leader_classification in {
            "EMERGING_LEADER",
            "STRONG_LEADER",
        }
    ):
        conflict = True

    if (
        technical_bias == "BULLISH"
        and leader_classification == "WEAK"
    ):
        conflict = True


    # -------------------------
    # Opportunity classification
    # -------------------------

    if conflict:
        opportunity = "REJECT"

    elif (
        technical_bias == "BULLISH"
        and technical_quality == "STRONG"
        and leader_score >= 80
    ):
        opportunity = "HIGH"

    elif (
        technical_bias == "BULLISH"
        and technical_quality in {
            "STRONG",
            "MODERATE",
        }
        and leader_score >= 65
    ):
        opportunity = "MODERATE"

    elif (
        technical_bias in {
            "BULLISH",
            "NEUTRAL",
        }
        and leader_score >= 45
    ):
        opportunity = "WATCHLIST"

    else:
        opportunity = "LOW"


    return {
        "opportunity": opportunity,
        "conflict": conflict,

        "technical_bias": technical_bias,
        "technical_quality": technical_quality,

        "leader_score": leader_score,
        "leader_classification": leader_classification,
    }