from __future__ import annotations

from math import isfinite
from typing import Any


CLOSED_SESSIONS = {
    "CLOSED",
    "POST_CLOSE",
    "CLOSED_WEEKEND",
    "CLOSED_HOLIDAY",
    "SPECIAL_CLOSED",
}


def _text(value: Any) -> str:
    return str(
        value if value is not None else ""
    ).strip().upper()


def _number(
    value: Any,
) -> float | None:

    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    if not isfinite(number):
        return None

    return number


def build_next_session_plan(
    scan_record: dict,
) -> dict:
    """
    Convert a completed closed-market scan record into
    a plan for the next trading session.

    IMPORTANT:
    READY_FOR_REVALIDATION does NOT mean BUY.

    A fresh market-open quote must revalidate the setup
    before any live entry decision is allowed.
    """

    if not isinstance(scan_record, dict):
        raise ValueError(
            "Scan record must be a dictionary."
        )

    symbol = _text(
        scan_record.get("symbol")
    )

    if not symbol:
        raise ValueError(
            "Scan record must contain a symbol."
        )

    market_session = _text(
        scan_record.get("market_session")
    )

    if not market_session:
        raise ValueError(
            "Market session is required."
        )

    # -------------------------------------------------
    # Next-session plans are CLOSED-market artifacts.
    # Never convert an OPEN-market evaluation into one.
    # -------------------------------------------------

    if market_session not in CLOSED_SESSIONS:
        return {
            "symbol": symbol,
            "status": "NOT_APPLICABLE",
            "plan_state": "NOT_APPLICABLE",
            "reason": (
                "NEXT_SESSION_PLAN_REQUIRES_"
                "CLOSED_MARKET_EVALUATION"
            ),
            "requires_live_revalidation": True,
        }

    decision = _text(
        scan_record.get("decision_state", scan_record.get("decision"))
    )

    opportunity_state = _text(
        scan_record.get("opportunity_state")
    )

    ranking_classification = _text(
        scan_record.get(
            "ranking_classification"
        )
    )

    technical_bias = _text(
        scan_record.get("technical_bias")
    )

    technical_quality = _text(
        scan_record.get(
            "technical_quality"
        )
    )

    reference_price = _number(
        scan_record.get(
            "reference_price"
        )
    )

    entry_price = _number(
        scan_record.get(
            "trade_plan",
            {},
        ).get("entry_price")
        if isinstance(
            scan_record.get("trade_plan"),
            dict,
        )
        else scan_record.get("entry_price")
    )

    stop_price = _number(
        scan_record.get(
            "trade_plan",
            {},
        ).get("stop_price")
        if isinstance(
            scan_record.get("trade_plan"),
            dict,
        )
        else scan_record.get("stop_price")
    )

    target1 = _number(
        scan_record.get(
            "trade_plan",
            {},
        ).get("target1")
        if isinstance(
            scan_record.get("trade_plan"),
            dict,
        )
        else scan_record.get("target1")
    )

    target2 = _number(
        scan_record.get(
            "trade_plan",
            {},
        ).get("target2")
        if isinstance(
            scan_record.get("trade_plan"),
            dict,
        )
        else scan_record.get("target2")
    )

    quantity = _number(
        scan_record.get(
            "trade_plan",
            {},
        ).get("quantity")
        if isinstance(
            scan_record.get("trade_plan"),
            dict,
        )
        else scan_record.get("quantity")
    )

    rr1 = _number(
        scan_record.get("rr1")
    )

    ranking_score = _number(
        scan_record.get("ranking_score")
    )

    leader_score = _number(
        scan_record.get("leader_score")
    )

    trade_plan = scan_record.get(
        "trade_plan"
    )

    trade_plan_status = ""

    if isinstance(trade_plan, dict):
        trade_plan_status = _text(
            trade_plan.get("status")
        )

    # -------------------------------------------------
    # Hard invalid setup
    # -------------------------------------------------

    if decision == "BLOCK":
        plan_state = "BLOCK"
        reason = "FINAL_DECISION_BLOCK"
    elif (
        trade_plan_status
        == "WAIT_FOR_STRUCTURE"
        or stop_price is None
        or target1 is None
    ):
        plan_state = "NO_VALID_SETUP"

        reason = (
            "VALID_RISK_STRUCTURE_NOT_AVAILABLE"
        )

    # -------------------------------------------------
    # Existing scanner rejected the opportunity.
    # -------------------------------------------------

    elif decision in {
        "AVOID",
        "REJECT",
        "REJECTED",
        "EXIT",
    }:
        plan_state = "AVOID_NEXT_SESSION"

        reason = (
            "CURRENT_SCAN_DOES_NOT_SUPPORT_"
            "A_NEXT_SESSION_ENTRY"
        )

    # -------------------------------------------------
    # Strong closed-market candidate.
    #
    # This is intentionally NOT BUY READY.
    # Tomorrow's fresh quote must validate it.
    # -------------------------------------------------

    elif decision in {
        "BUY",
        "BUY_READY",
        "QUALIFIED",
    }:
        plan_state = (
            "READY_FOR_REVALIDATION"
        )

        reason = (
            "CLOSED_MARKET_SETUP_QUALIFIED_"
            "AWAITING_FRESH_OPEN_REVALIDATION"
        )

    # -------------------------------------------------
    # Setup is interesting but not strong enough yet.
    # -------------------------------------------------

    else:
        plan_state = (
            "WATCH_NEXT_SESSION"
        )

        reason = (
            "SETUP_REQUIRES_FURTHER_"
            "CONFIRMATION"
        )

    return {
        "symbol": symbol,

        "status": "PLANNED",

        "plan_state": plan_state,

        "reason": reason,

        "source_market_session": (
            market_session
        ),

        "source_decision": decision,

        "opportunity_state": (
            opportunity_state
        ),

        "technical_bias": (
            technical_bias
        ),

        "technical_quality": (
            technical_quality
        ),

        "ranking_classification": (
            ranking_classification
        ),

        "ranking_score": (
            ranking_score
        ),

        "leader_score": (
            leader_score
        ),

        "reference_price": (
            reference_price
        ),

        "planned_entry_price": (
            entry_price
        ),

        "planned_stop_price": (
            stop_price
        ),

        "planned_target1": (
            target1
        ),

        "planned_target2": (
            target2
        ),

        "planned_quantity": (
            int(quantity)
            if quantity is not None
            and quantity >= 0
            else 0
        ),

        "rr1": rr1,

        # Critical safety contract:
        # closed-market qualification never becomes
        # an automatic next-day BUY.
        "requires_live_revalidation": True,

        "live_decision": None,

        "data_sources": (
            scan_record.get(
                "data_sources",
                {},
            )
        ),

        "data_timestamps": (
            scan_record.get(
                "data_timestamps",
                {},
            )
        ),
    }


def build_next_session_plans(
    scan_records: list[dict],
) -> dict:
    """
    Build next-session plans for multiple completed
    scan records without allowing one bad record to
    destroy the entire batch.
    """

    if not isinstance(scan_records, list):
        raise ValueError(
            "Scan records must be a list."
        )

    ready = []
    watch = []
    avoid = []
    no_setup = []
    blocked = []

    for record in scan_records:

        try:
            plan = build_next_session_plan(
                record
            )

        except Exception as error:
            symbol = None

            if isinstance(record, dict):
                symbol = (
                    record.get("symbol")
                )

            blocked.append(
                {
                    "symbol": symbol,
                    "status": "BLOCKED",
                    "reason": (
                        "NEXT_SESSION_PLAN_ERROR"
                    ),
                    "error": str(error),
                }
            )

            continue

        state = plan.get(
            "plan_state"
        )

        if state == (
            "READY_FOR_REVALIDATION"
        ):
            ready.append(plan)

        elif state == (
            "WATCH_NEXT_SESSION"
        ):
            watch.append(plan)

        elif state == (
            "AVOID_NEXT_SESSION"
        ):
            avoid.append(plan)

        elif state == "NO_VALID_SETUP":
            no_setup.append(plan)

        elif state == "NOT_APPLICABLE":
            blocked.append(
                {
                    **plan,
                    "status": "BLOCKED",
                }
            )

        elif state == "BLOCK":
            blocked.append({**plan, "status": "BLOCKED"})

        else:
            blocked.append(
                {
                    **plan,
                    "status": "BLOCKED",
                    "reason": (
                        "UNKNOWN_NEXT_SESSION_STATE"
                    ),
                }
            )

    return {
        "ready_for_revalidation": ready,
        "watch_next_session": watch,
        "avoid_next_session": avoid,
        "no_valid_setup": no_setup,
        "blocked": blocked,

        "ready_count": len(ready),
        "watch_count": len(watch),
        "avoid_count": len(avoid),
        "no_setup_count": len(no_setup),
        "blocked_count": len(blocked),

        "total_count": len(scan_records),
    }
