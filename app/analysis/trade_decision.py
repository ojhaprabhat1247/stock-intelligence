def make_trade_decision(
    opportunity_state: dict,
    trade_plan: dict,
) -> dict:

    opportunity = opportunity_state[
        "opportunity"
    ]

    conflict = opportunity_state[
        "conflict"
    ]

    risk_status = trade_plan[
        "status"
    ]

    risk_reason = trade_plan.get(
        "reason"
    )

    # -------------------------
    # 1. Waiting for structure
    # -------------------------

    if risk_status == "WAIT_FOR_STRUCTURE":

        # Opportunity conflict still means reject.
        if conflict:
            return {
                "decision": "REJECT",
                "reason": "OPPORTUNITY_CONFLICT",
                "risk_reason": risk_reason,
                "opportunity": opportunity,

                "entry_price": trade_plan.get(
                    "entry_price"
                ),

                "stop_price": None,
                "target1": None,
                "target2": None,
                "quantity": 0,
                "actual_risk": 0.0,
            }

        # Good setup, but safe stop structure
        # is not available yet.
        if opportunity in {
            "HIGH",
            "MODERATE",
            "WATCHLIST",
        }:
            return {
                "decision": "WATCHLIST",
                "reason": "WAIT_FOR_VALID_STRUCTURE",
                "risk_reason": risk_reason,
                "opportunity": opportunity,

                "entry_price": trade_plan.get(
                    "entry_price"
                ),

                "stop_price": None,
                "target1": None,
                "target2": None,
                "quantity": 0,
                "actual_risk": 0.0,
            }

        # Weak opportunity remains rejected.
        return {
            "decision": "REJECT",
            "reason": "LOW_OPPORTUNITY",
            "risk_reason": risk_reason,
            "opportunity": opportunity,

            "entry_price": trade_plan.get(
                "entry_price"
            ),

            "stop_price": None,
            "target1": None,
            "target2": None,
            "quantity": 0,
            "actual_risk": 0.0,
        }

    # -------------------------
    # 2. Risk always has veto
    # -------------------------

    if risk_status != "VALID":
        return {
            "decision": "REJECT",
            "reason": "RISK_REJECTED",
            "risk_reason": risk_reason,
            "opportunity": opportunity,
        }

    # -------------------------
    # 3. Opportunity conflict
    # -------------------------

    if conflict:
        return {
            "decision": "REJECT",
            "reason": "OPPORTUNITY_CONFLICT",
            "risk_reason": None,
            "opportunity": opportunity,
        }

    # -------------------------
    # 4. Opportunity decision
    # -------------------------

    if opportunity in {
        "HIGH",
        "MODERATE",
    }:
        decision = "QUALIFIED"
        reason = "SETUP_AND_RISK_VALID"

    elif opportunity == "WATCHLIST":
        decision = "WATCHLIST"
        reason = "WAIT_FOR_BETTER_CONFIRMATION"

    else:
        decision = "REJECT"
        reason = "LOW_OPPORTUNITY"

    return {
        "decision": decision,
        "reason": reason,
        "risk_reason": None,
        "opportunity": opportunity,

        "entry_price": trade_plan.get(
            "entry_price"
        ),

        "stop_price": trade_plan.get(
            "stop_price"
        ),

        "target1": trade_plan.get(
            "target1"
        ),

        "target2": trade_plan.get(
            "target2"
        ),

        "quantity": trade_plan.get(
            "quantity"
        ),

        "actual_risk": trade_plan.get(
            "actual_risk"
        ),
    }