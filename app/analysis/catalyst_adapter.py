from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.analysis.catalyst_engine import CatalystEvent


CATALYST_ADAPTER_VERSION = (
    "nse-financial-catalyst-v1.4.1"
)


def _number(value: Any) -> float | None:
    if value is None:
        return None

    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _get_value(
    period: Any,
    *names: str,
) -> float | None:
    for name in names:
        if isinstance(period, dict):
            value = period.get(name)
        else:
            value = getattr(
                period,
                name,
                None,
            )

        number = _number(value)

        if number is not None:
            return number

    return None


def _growth(
    current: float | None,
    previous: float | None,
) -> float | None:
    if (
        current is None
        or previous is None
        or previous == 0
    ):
        return None

    return (
        (current - previous)
        / abs(previous)
        * 100.0
    )


def _margin(
    profit: float | None,
    revenue: float | None,
) -> float | None:
    if (
        profit is None
        or revenue is None
        or revenue == 0
    ):
        return None

    return (
        profit
        / abs(revenue)
        * 100.0
    )


def _difference(
    current: float | None,
    previous: float | None,
) -> float | None:
    if current is None or previous is None:
        return None

    return current - previous


def _clamp(
    value: float,
    low: float = 0.0,
    high: float = 100.0,
) -> float:
    return max(
        low,
        min(high, float(value)),
    )


def _timestamp(
    value: Any,
) -> datetime | None:
    if value is None:
        return None

    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(
                tzinfo=timezone.utc
            )

        return value

    if isinstance(value, str):
        text = value.strip()

        if not text:
            return None

        try:
            parsed = datetime.fromisoformat(
                text.replace(
                    "Z",
                    "+00:00",
                )
            )

            if parsed.tzinfo is None:
                parsed = parsed.replace(
                    tzinfo=timezone.utc
                )

            return parsed

        except ValueError:
            return None

    return None


def _period_name(period: Any) -> str:
    if isinstance(period, dict):
        value = period.get("period")
    else:
        value = getattr(
            period,
            "period",
            None,
        )

    return (
        str(value)
        if value is not None
        else "UNKNOWN"
    )


def _get_text(
    period: Any,
    name: str,
) -> str | None:
    if isinstance(period, dict):
        value = period.get(name)
    else:
        value = getattr(period, name, None)

    if value is None:
        return None

    text = str(value).strip()
    return text or None


def _operating_evidence_quality(
    metric: str | None,
    provenance: str | None,
) -> tuple[str, float]:
    if metric is None:
        return "UNAVAILABLE", 0.0

    provenance_upper = (provenance or "").upper()
    if provenance_upper.startswith("DERIVED_"):
        # PBT-based EBIT/EBITDA can include non-operating, other-income,
        # and exceptional effects. Keep the values for context but reduce
        # their influence as operating evidence.
        return "DERIVED_PROXY", 0.55

    # Backward-compatible path for explicitly supplied/reported metrics.
    return "REPORTED_OR_UPSTREAM", 1.0


def _snapshot(
    period: Any,
) -> dict[str, float | None]:

    revenue = _get_value(
        period,
        "revenue",
    )

    ebitda = _get_value(
        period,
        "ebitda",
    )

    ebit = _get_value(
        period,
        "ebit",
    )

    pbt = _get_value(
        period,
        "pbt",
    )

    tax_expense = _get_value(
        period,
        "tax_expense",
    )

    exceptional_items = _get_value(
        period,
        "exceptional_items",
    )

    adjusted_pat = _get_value(
        period,
        "adjusted_pat",
    )

    pat = _get_value(
        period,
        "pat",
    )

    eps = _get_value(
        period,
        "eps",
    )

    # EBITDA is preferred as operating-profit evidence.
    # EBIT is fallback when EBITDA is unavailable.
    operating_profit = (
        ebitda
        if ebitda is not None
        else ebit
    )

    operating_metric = (
        "EBITDA"
        if ebitda is not None
        else (
            "EBIT"
            if ebit is not None
            else None
        )
    )

    operating_provenance = (
        _get_text(period, "ebitda_provenance")
        if operating_metric == "EBITDA"
        else (
            _get_text(period, "ebit_provenance")
            if operating_metric == "EBIT"
            else None
        )
    )
    operating_quality, operating_factor = _operating_evidence_quality(
        operating_metric, operating_provenance
    )

    return {
        "revenue": revenue,
        "ebitda": ebitda,
        "ebit": ebit,
        "operating_profit": operating_profit,
        "operating_metric": operating_metric,
        "operating_metric_provenance": operating_provenance,
        "operating_evidence_quality": operating_quality,
        "operating_evidence_factor": operating_factor,
        "operating_margin": _margin(
            operating_profit,
            revenue,
        ),
        "pbt": pbt,
        "tax_expense": tax_expense,
        "exceptional_items": exceptional_items,
        "adjusted_pat": adjusted_pat,
        "pat": pat,
        "eps": eps,
    }


def _comparison(
    current: dict[str, Any],
    previous: dict[str, Any],
) -> dict[str, float | None]:

    return {
        "revenue_growth": _growth(
            current["revenue"],
            previous["revenue"],
        ),
        "ebitda_growth": _growth(
            current["ebitda"],
            previous["ebitda"],
        ),
        "ebit_growth": _growth(
            current["ebit"],
            previous["ebit"],
        ),
        "operating_profit_growth": _growth(
            current["operating_profit"],
            previous["operating_profit"],
        ),
        "operating_margin_change": _difference(
            current["operating_margin"],
            previous["operating_margin"],
        ),
        "pbt_growth": _growth(
            current["pbt"],
            previous["pbt"],
        ),
        "adjusted_pat_growth": _growth(
            current["adjusted_pat"],
            previous["adjusted_pat"],
        ),
        "pat_growth": _growth(
            current["pat"],
            previous["pat"],
        ),
        "eps_growth": _growth(
            current["eps"],
            previous["eps"],
        ),
    }


def _signal(
    growth: float | None,
    *,
    positive: float = 10.0,
    negative: float = -10.0,
) -> int | None:

    if growth is None:
        return None

    if growth >= positive:
        return 1

    if growth <= negative:
        return -1

    return 0


def _margin_signal(
    change: float | None,
) -> int | None:

    if change is None:
        return None

    # Margin changes are percentage-points,
    # not growth percentages.
    if change >= 1.0:
        return 1

    if change <= -1.0:
        return -1

    return 0


def _result_direction(
    *,
    operating_evidence_factor: float,
    revenue_growth: float | None,
    operating_profit_growth: float | None,
    operating_margin_change: float | None,
    pat_growth: float | None,
    eps_growth: float | None,
) -> tuple[str, float]:

    weighted_signals: list[
        tuple[int, float]
    ] = []

    signal = _signal(
        revenue_growth
    )
    if signal is not None:
        weighted_signals.append(
            (signal, 1.00)
        )

    signal = _signal(
        operating_profit_growth
    )
    if signal is not None:
        weighted_signals.append(
            (signal, 1.75 * operating_evidence_factor)
        )

    signal = _margin_signal(
        operating_margin_change
    )
    if signal is not None:
        weighted_signals.append(
            (signal, 1.25 * operating_evidence_factor)
        )

    signal = _signal(
        pat_growth
    )
    if signal is not None:
        weighted_signals.append(
            (signal, 0.85)
        )

    signal = _signal(
        eps_growth
    )
    if signal is not None:
        weighted_signals.append(
            (signal, 0.65)
        )

    if not weighted_signals:
        return "NEUTRAL", 0.0

    weighted_sum = sum(
        direction * weight
        for direction, weight
        in weighted_signals
    )

    total_weight = sum(
        weight
        for _, weight
        in weighted_signals
    )

    normalized = (
        weighted_sum
        / total_weight
        if total_weight
        else 0.0
    )

    if normalized >= 0.30:
        return "POSITIVE", normalized

    if normalized <= -0.30:
        return "NEGATIVE", normalized

    return "NEUTRAL", normalized


def _detect_profit_divergence(
    *,
    operating_evidence_factor: float,
    revenue_growth: float | None,
    operating_profit_growth: float | None,
    operating_margin_change: float | None,
    pat_growth: float | None,
    eps_growth: float | None,
) -> tuple[bool, str | None]:

    raw_operating_supportive = (
        (
            operating_profit_growth is not None
            and operating_profit_growth >= 10.0
        )
        or (
            operating_margin_change is not None
            and operating_margin_change >= 1.0
        )
    )

    operating_supportive = (
        operating_evidence_factor >= 0.75
        and raw_operating_supportive
    )

    bottom_line_weak = (
        (
            pat_growth is not None
            and pat_growth <= -10.0
        )
        or (
            eps_growth is not None
            and eps_growth <= -10.0
        )
    )

    revenue_supportive = (
        revenue_growth is not None
        and revenue_growth >= 5.0
    )

    if (
        operating_supportive
        and bottom_line_weak
    ):
        return (
            True,
            "OPERATING_STRONG_BOTTOM_LINE_WEAK",
        )

    if (
        raw_operating_supportive
        and bottom_line_weak
        and operating_evidence_factor < 0.75
    ):
        return (
            True,
            "OPERATING_PROXY_STRONG_BOTTOM_LINE_WEAK_UNCONFIRMED",
        )

    if (
        revenue_supportive
        and bottom_line_weak
        and operating_profit_growth is None
    ):
        return (
            True,
            "REVENUE_STRONG_BOTTOM_LINE_WEAK_OPERATING_DATA_MISSING",
        )

    return False, None


def _materiality(
    *,
    operating_evidence_factor: float,
    revenue_growth: float | None,
    operating_profit_growth: float | None,
    operating_margin_change: float | None,
    pat_growth: float | None,
    eps_growth: float | None,
) -> float:

    weighted_changes: list[
        tuple[float, float]
    ] = []

    def add(
        value: float | None,
        weight: float,
        cap: float = 100.0,
    ) -> None:
        if value is None:
            return

        weighted_changes.append(
            (
                min(
                    abs(value),
                    cap,
                ),
                weight,
            )
        )

    add(
        revenue_growth,
        1.00,
    )

    add(
        operating_profit_growth,
        1.75 * operating_evidence_factor,
    )

    # 1 percentage-point margin change is meaningful,
    # so scale it for materiality comparison.
    if operating_margin_change is not None:
        add(
            operating_margin_change * 10.0,
            1.25 * operating_evidence_factor,
            50.0,
        )

    add(
        pat_growth,
        0.85,
    )

    add(
        eps_growth,
        0.65,
    )

    if not weighted_changes:
        return 25.0

    weighted_sum = sum(
        value * weight
        for value, weight
        in weighted_changes
    )

    weight_sum = sum(
        weight
        for _, weight
        in weighted_changes
    )

    average_change = (
        weighted_sum
        / weight_sum
    )

    return _clamp(
        25.0
        + average_change * 1.20,
        25.0,
        90.0,
    )


def _data_confidence(
    *,
    operating_evidence_factor: float,
    revenue_growth: float | None,
    operating_profit_growth: float | None,
    operating_margin_change: float | None,
    pat_growth: float | None,
    eps_growth: float | None,
    comparison_method: str,
) -> float:

    score = 0.0

    if revenue_growth is not None:
        score += 18.0

    if operating_profit_growth is not None:
        score += 30.0 * operating_evidence_factor

    if operating_margin_change is not None:
        score += 20.0 * operating_evidence_factor

    if pat_growth is not None:
        score += 16.0

    if eps_growth is not None:
        score += 11.0

    # Full evidence = 95 max before freshness
    # gets handled by Catalyst Engine.
    confidence = min(
        score,
        95.0,
    )

    if comparison_method == "QOQ_FALLBACK":
        confidence *= 0.80

    return _clamp(
        confidence
    )


def financial_history_to_catalyst_events(
    history: Any,
) -> tuple[CatalystEvent, ...]:

    if history is None:
        return ()

    source = getattr(
        history,
        "source",
        None,
    )

    if source != "NSE_OFFICIAL_FILINGS":
        return ()

    symbol = str(
        getattr(
            history,
            "symbol",
            "",
        )
    ).strip().upper()

    if not symbol:
        return ()

    quarterly = list(
        getattr(
            history,
            "quarterly",
            (),
        )
        or ()
    )

    if len(quarterly) < 2:
        return ()

    latest = quarterly[-1]
    previous_quarter = quarterly[-2]

    latest_values = _snapshot(
        latest
    )

    qoq_previous_values = _snapshot(
        previous_quarter
    )

    qoq = _comparison(
        latest_values,
        qoq_previous_values,
    )

    if len(quarterly) >= 5:
        primary_period = quarterly[-5]

        primary_values = _snapshot(
            primary_period
        )

        primary = _comparison(
            latest_values,
            primary_values,
        )

        comparison_method = "YOY"

    else:
        primary_period = previous_quarter
        primary_values = qoq_previous_values
        primary = qoq
        comparison_method = "QOQ_FALLBACK"

    useful_values = (
        primary["revenue_growth"],
        primary["operating_profit_growth"],
        primary["operating_margin_change"],
        primary["pat_growth"],
        primary["eps_growth"],
    )

    if all(
        value is None
        for value in useful_values
    ):
        return ()

    direction, directional_score = (
        _result_direction(
            operating_evidence_factor=latest_values[
                "operating_evidence_factor"
            ],
            revenue_growth=primary[
                "revenue_growth"
            ],
            operating_profit_growth=primary[
                "operating_profit_growth"
            ],
            operating_margin_change=primary[
                "operating_margin_change"
            ],
            pat_growth=primary[
                "pat_growth"
            ],
            eps_growth=primary[
                "eps_growth"
            ],
        )
    )

    (
        profit_divergence,
        divergence_type,
    ) = _detect_profit_divergence(
        operating_evidence_factor=latest_values[
            "operating_evidence_factor"
        ],
        revenue_growth=primary[
            "revenue_growth"
        ],
        operating_profit_growth=primary[
            "operating_profit_growth"
        ],
        operating_margin_change=primary[
            "operating_margin_change"
        ],
        pat_growth=primary[
            "pat_growth"
        ],
        eps_growth=primary[
            "eps_growth"
        ],
    )

    materiality = _materiality(
        operating_evidence_factor=latest_values[
            "operating_evidence_factor"
        ],
        revenue_growth=primary[
            "revenue_growth"
        ],
        operating_profit_growth=primary[
            "operating_profit_growth"
        ],
        operating_margin_change=primary[
            "operating_margin_change"
        ],
        pat_growth=primary[
            "pat_growth"
        ],
        eps_growth=primary[
            "eps_growth"
        ],
    )
    confidence = _data_confidence(
        operating_evidence_factor=latest_values[
            "operating_evidence_factor"
        ],
        revenue_growth=primary[
            "revenue_growth"
        ],
        operating_profit_growth=primary[
            "operating_profit_growth"
        ],
        operating_margin_change=primary[
            "operating_margin_change"
        ],
        pat_growth=primary[
            "pat_growth"
        ],
        eps_growth=primary[
            "eps_growth"
        ],
        comparison_method=(
            comparison_method
        ),
    )

    if confidence <= 0.0:
        return ()

    latest_period = _period_name(
        latest
    )

    comparison_period = _period_name(
        primary_period
    )

    qoq_period = _period_name(
        previous_quarter
    )

    published_at = _timestamp(
        getattr(
            history,
            "source_timestamp",
            None,
        )
    )

    evidence: list[str] = []

    label = (
        "YoY"
        if comparison_method == "YOY"
        else "QoQ fallback"
    )

    mapping = (
        (
            "Revenue",
            primary[
                "revenue_growth"
            ],
            "%",
        ),
        (
            (
                (
                    f"Derived {latest_values['operating_metric']} proxy"
                    if latest_values["operating_evidence_quality"] == "DERIVED_PROXY"
                    else latest_values["operating_metric"]
                )
                or "Operating metric"
            ),
            primary[
                "operating_profit_growth"
            ],
            "%",
        ),
        (
            (
                "Derived operating-margin proxy"
                if latest_values["operating_evidence_quality"] == "DERIVED_PROXY"
                else "Operating margin"
            ),
            primary[
                "operating_margin_change"
            ],
            "pp",
        ),
        (
            "PAT",
            primary[
                "pat_growth"
            ],
            "%",
        ),
        (
            "EPS",
            primary[
                "eps_growth"
            ],
            "%",
        ),
    )

    for (
        name,
        value,
        suffix,
    ) in mapping:

        if value is None:
            continue

        evidence.append(
            f"{name} {label} change "
            f"{value:.2f}{suffix}"
        )

    if profit_divergence:
        evidence.append(
            "Bottom-line performance diverges "
            "from operating/revenue performance; "
            "non-operating or exceptional-item "
            "distortion should be checked"
        )

    event = CatalystEvent(
        event_id=(
            f"NSE_RESULTS:"
            f"{symbol}:"
            f"{latest_period}"
        ),
        event_type="RESULTS",
        direction=direction,
        materiality=round(
            materiality,
            2,
        ),
        confidence=round(
            confidence,
            2,
        ),
        published_at=published_at,
        source="NSE_OFFICIAL_FILINGS",
        title=(
            f"{symbol} financial results "
            f"{latest_period}"
        ),
        metadata={
            "adapter_version": (
                CATALYST_ADAPTER_VERSION
            ),
            "symbol": symbol,
            "latest_period": (
                latest_period
            ),
            "comparison_method": (
                comparison_method
            ),
            "comparison_period": (
                comparison_period
            ),
            "qoq_comparison_period": (
                qoq_period
            ),

            "operating_metric_used": (
                latest_values[
                    "operating_metric"
                ]
            ),

            "directional_score": round(
                directional_score,
                4,
            ),

            "profit_divergence": (
                profit_divergence
            ),

            "divergence_type": (
                divergence_type
            ),

            "possible_non_operating_distortion": (
                profit_divergence
                or latest_values["operating_evidence_quality"] == "DERIVED_PROXY"
            ),

            "revenue_growth": (
                primary[
                    "revenue_growth"
                ]
            ),

            "ebitda_growth": (
                primary[
                    "ebitda_growth"
                ]
            ),

            "ebit_growth": (
                primary[
                    "ebit_growth"
                ]
            ),

            "operating_profit_growth": (
                primary[
                    "operating_profit_growth"
                ]
            ),

            "operating_margin_change": (
                primary[
                    "operating_margin_change"
                ]
            ),

            "profit_growth": (
                primary[
                    "pat_growth"
                ]
            ),

            "eps_growth": (
                primary[
                    "eps_growth"
                ]
            ),

            "qoq_revenue_growth": (
                qoq[
                    "revenue_growth"
                ]
            ),

            "qoq_ebitda_growth": (
                qoq[
                    "ebitda_growth"
                ]
            ),

            "qoq_ebit_growth": (
                qoq[
                    "ebit_growth"
                ]
            ),

            "qoq_operating_profit_growth": (
                qoq[
                    "operating_profit_growth"
                ]
            ),

            "qoq_operating_margin_change": (
                qoq[
                    "operating_margin_change"
                ]
            ),

            "qoq_profit_growth": (
                qoq[
                    "pat_growth"
                ]
            ),

            "qoq_eps_growth": (
                qoq[
                    "eps_growth"
                ]
            ),

            "latest_revenue": (
                latest_values["revenue"]
            ),

            "comparison_revenue": (
                primary_values[
                    "revenue"
                ]
            ),

            "latest_ebitda": (
                latest_values["ebitda"]
            ),

            "comparison_ebitda": (
                primary_values["ebitda"]
            ),

            "latest_ebit": (
                latest_values["ebit"]
            ),

            "comparison_ebit": (
                primary_values["ebit"]
            ),

            "latest_operating_profit": (
                latest_values[
                    "operating_profit"
                ]
            ),

            "comparison_operating_profit": (
                primary_values[
                    "operating_profit"
                ]
            ),

            "latest_operating_margin": (
                latest_values[
                    "operating_margin"
                ]
            ),

            "comparison_operating_margin": (
                primary_values[
                    "operating_margin"
                ]
            ),

            "latest_pbt": (
                latest_values["pbt"]
            ),

            "comparison_pbt": (
                primary_values["pbt"]
            ),

            "pbt_growth": (
                primary["pbt_growth"]
            ),

            "latest_tax_expense": (
                latest_values["tax_expense"]
            ),

            "comparison_tax_expense": (
                primary_values["tax_expense"]
            ),

            "latest_exceptional_items": (
                latest_values["exceptional_items"]
            ),

            "comparison_exceptional_items": (
                primary_values["exceptional_items"]
            ),

            "latest_adjusted_profit": (
                latest_values["adjusted_pat"]
            ),

            "comparison_adjusted_profit": (
                primary_values["adjusted_pat"]
            ),

            "adjusted_profit_growth": (
                primary["adjusted_pat_growth"]
            ),

            "latest_profit": (
                latest_values["pat"]
            ),

            "comparison_profit": (
                primary_values["pat"]
            ),

            "latest_eps": (
                latest_values["eps"]
            ),

            "comparison_eps": (
                primary_values["eps"]
            ),

            # Backward compatibility
            "previous_revenue": (
                primary_values["revenue"]
            ),
            "previous_profit": (
                primary_values["pat"]
            ),
            "previous_eps": (
                primary_values["eps"]
            ),

            "evidence": tuple(
                evidence
            ),

            "verified_source": True,

            # Exceptional items are preserved when the official filing
            # exposes them. Adjusted PAT is only marked available when an
            # upstream parser/provider has produced a verified value; this
            # adapter never invents a tax adjustment.
            "exceptional_items_available": (
                latest_values["exceptional_items"] is not None
            ),
            "adjusted_profit_available": (
                latest_values["adjusted_pat"] is not None
            ),
            "adjusted_profit_policy": (
                "VERIFIED_UPSTREAM_ONLY"
            ),
            "operating_metric_provenance": (
                latest_values["operating_metric_provenance"]
            ),
            "operating_evidence_quality": (
                latest_values["operating_evidence_quality"]
            ),
            "operating_evidence_factor": (
                latest_values["operating_evidence_factor"]
            ),
            "operating_metric_is_proxy": (
                latest_values["operating_evidence_quality"] == "DERIVED_PROXY"
            ),
        },
    )

    return (event,)


def financial_payload_to_catalyst_events(
    payload: Any,
) -> tuple[CatalystEvent, ...]:

    return financial_history_to_catalyst_events(
        payload
    )
