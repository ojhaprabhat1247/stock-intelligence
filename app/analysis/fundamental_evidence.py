from __future__ import annotations

from typing import Any


SUPPORTIVE_TRAJECTORIES = {
    "RAPIDLY_IMPROVING",
    "IMPROVING",
    "TURNAROUND",
}

NEGATIVE_TRAJECTORIES = {
    "DETERIORATING",
}

POSITIVE_CLASSIFICATIONS = {
    "STRONG",
    "GOOD",
}


def _upper(
    value: Any,
) -> str:

    if value is None:
        return "UNKNOWN"

    value = str(
        value
    ).strip().upper()

    return (
        value
        if value
        else "UNKNOWN"
    )


def _is_bad_cashflow_quality(
    value: Any,
) -> bool:

    value = _upper(
        value
    )

    bad_words = (
        "WEAK",
        "POOR",
        "NEGATIVE",
        "UNSUPPORTED",
    )

    return any(
        word in value
        for word in bad_words
    )


def build_fundamental_evidence(
    service_result,
) -> dict:

    status = _upper(
        getattr(
            service_result,
            "status",
            None,
        )
    )

    analysis = getattr(
        service_result,
        "analysis",
        None,
    )

    if (
        status != "AVAILABLE"
        or analysis is None
    ):
        return {
            "status": status,

            "support_state": (
                "UNAVAILABLE"
            ),

            "score": None,

            "classification": (
                "UNKNOWN"
            ),

            "confidence": 0.0,

            "trajectory": (
                "UNKNOWN"
            ),

            "revenue_trend": (
                "UNKNOWN"
            ),

            "profit_trend": (
                "UNKNOWN"
            ),

            "cashflow_trend": (
                "UNKNOWN"
            ),

            "cashflow_quality": (
                "UNKNOWN"
            ),

            "turnaround": False,

            "acceleration": False,

            "warnings": (),

            "source": getattr(
                service_result,
                "source",
                None,
            ),

            "source_timestamp": getattr(
                service_result,
                "source_timestamp",
                None,
            ),

            "error": getattr(
                service_result,
                "error",
                None,
            ),
        }

    score = getattr(
        analysis,
        "score",
        None,
    )

    trajectory = getattr(
        analysis,
        "trajectory",
        None,
    )

    cashflow = getattr(
        analysis,
        "cashflow",
        None,
    )

    total_score = getattr(
        score,
        "total_score",
        None,
    )

    classification = _upper(
        getattr(
            score,
            "classification",
            None,
        )
    )

    confidence = getattr(
        score,
        "confidence",
        0.0,
    )

    overall_trajectory = _upper(
        getattr(
            trajectory,
            "overall",
            None,
        )
    )

    revenue_trend = _upper(
        getattr(
            trajectory,
            "revenue",
            None,
        )
    )

    profit_trend = _upper(
        getattr(
            trajectory,
            "profit",
            None,
        )
    )

    cashflow_trend = _upper(
        getattr(
            trajectory,
            "cashflow",
            None,
        )
    )

    turnaround = bool(
        getattr(
            trajectory,
            "turnaround_detected",
            False,
        )
    )

    acceleration = bool(
        getattr(
            trajectory,
            "acceleration_detected",
            False,
        )
    )

    cashflow_quality = _upper(
        getattr(
            cashflow,
            "profit_quality",
            None,
        )
    )

    warnings = tuple(
        getattr(
            analysis,
            "warnings",
            (),
        )
        or ()
    )

    # ==========================================
    # Evidence interpretation
    # ==========================================

    if (
        overall_trajectory
        in NEGATIVE_TRAJECTORIES
        and _is_bad_cashflow_quality(
            cashflow_quality
        )
    ):
        support_state = (
            "CAUTION"
        )

    elif (
        classification == "WEAK"
        and overall_trajectory
        not in SUPPORTIVE_TRAJECTORIES
        and not turnaround
    ):
        support_state = (
            "CAUTION"
        )

    elif (
        overall_trajectory
        in SUPPORTIVE_TRAJECTORIES
        or turnaround
        or acceleration
    ):
        support_state = (
            "SUPPORTIVE"
        )

    elif (
        classification
        in POSITIVE_CLASSIFICATIONS
    ):
        support_state = (
            "SUPPORTIVE"
        )

    else:
        support_state = (
            "NEUTRAL"
        )

    return {
        "status": status,

        "support_state": (
            support_state
        ),

        "score": total_score,

        "classification": (
            classification
        ),

        "confidence": (
            float(
                confidence
            )
            if confidence is not None
            else 0.0
        ),

        "fundamental_view": _upper(
            getattr(
                analysis,
                "fundamental_view",
                None,
            )
        ),

        "trajectory": (
            overall_trajectory
        ),

        "revenue_trend": (
            revenue_trend
        ),

        "profit_trend": (
            profit_trend
        ),

        "cashflow_trend": (
            cashflow_trend
        ),

        "cashflow_quality": (
            cashflow_quality
        ),

        "turnaround": (
            turnaround
        ),

        "acceleration": (
            acceleration
        ),

        "warnings": warnings,

        "source": getattr(
            analysis,
            "source",
            None,
        ),

        "source_timestamp": getattr(
            analysis,
            "source_timestamp",
            None,
        ),

        "error": None,
    }


def apply_fundamental_overlay(
    scan_record: dict,
    evidence: dict,
) -> dict:

    if not isinstance(
        scan_record,
        dict,
    ):
        raise ValueError(
            "scan_record must be a dictionary"
        )

    if not isinstance(
        evidence,
        dict,
    ):
        raise ValueError(
            "evidence must be a dictionary"
        )

    result = scan_record.copy()

    original_decision = _upper(
        result.get(
            "decision"
        )
    )

    result[
        "decision_before_fundamentals"
    ] = original_decision

    result[
        "fundamental"
    ] = evidence

    result[
        "fundamental_support_state"
    ] = evidence.get(
        "support_state"
    )

    result[
        "fundamental_score"
    ] = evidence.get(
        "score"
    )

    result[
        "fundamental_classification"
    ] = evidence.get(
        "classification"
    )

    result[
        "fundamental_trajectory"
    ] = evidence.get(
        "trajectory"
    )

    # ==========================================
    # Important:
    # Fundamentals never rescue a technically
    # rejected setup.
    # ==========================================

    if original_decision == "REJECT":

        result[
            "fundamental_decision_effect"
        ] = "NO_UPGRADE"

        return result

    # Existing technical WATCHLIST stays watch.
    # Fundamentals cannot create an entry signal.

    if original_decision == "WATCHLIST":

        result[
            "fundamental_decision_effect"
        ] = "NO_UPGRADE"

        return result

    # ==========================================
    # Technical QUALIFIED candidate
    # ==========================================

    if original_decision == "QUALIFIED":

        support_state = _upper(
            evidence.get(
                "support_state"
            )
        )

        # We do not allow a final qualified
        # recommendation when fundamental data
        # could not be verified.

        if support_state == "UNAVAILABLE":

            result[
                "decision"
            ] = "WATCHLIST"

            result[
                "reason"
            ] = (
                "FUNDAMENTALS_NOT_VERIFIED"
            )

            result[
                "fundamental_decision_effect"
            ] = "DOWNGRADED"

            return result

        # Deteriorating / poor quality company
        # does not become an automatic REJECT.
        #
        # It moves to WATCHLIST so technical
        # strength can be monitored without
        # ignoring financial deterioration.

        if support_state == "CAUTION":

            result[
                "decision"
            ] = "WATCHLIST"

            result[
                "reason"
            ] = (
                "FUNDAMENTAL_CAUTION"
            )

            result[
                "fundamental_decision_effect"
            ] = "DOWNGRADED"

            return result

        result[
            "fundamental_decision_effect"
        ] = (
            "CONFIRMED"
            if support_state
            == "SUPPORTIVE"
            else "NEUTRAL"
        )

        return result

    result[
        "fundamental_decision_effect"
    ] = "NONE"

    return result