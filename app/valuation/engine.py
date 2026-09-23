"""Business-conditioned valuation interpretation; no decision authority."""
from dataclasses import replace

from app.fundamentals.fundamental_engine import analyze_fundamentals
from .inputs import (SHARE_BASIS_UNVERIFIED, company_policy_eligibility, earnings_denominator,
    eligible_history, eps_scope_warnings, number, share_basis_comparability, utc, valid_price)
from .models import ValuationAnalysis, ValuationMetric, ValuationState
from .policy import METRIC_WEIGHTS, POLICY, STATE_SCORES


def empty_metrics():
    reasons = {"pe": "EPS_UNAVAILABLE", "earnings_yield": "EPS_UNAVAILABLE",
        "pb": "NO_VERIFIED_BOOK_VALUE_PER_SHARE_OR_SHARE_COUNT",
        "ev_ebitda": "NO_VERIFIED_ENTERPRISE_VALUE_OR_SHARE_COUNT",
        "price_sales": "NO_VERIFIED_MARKET_CAP_OR_SHARE_COUNT",
        "fcf_yield": "NO_VERIFIED_MARKET_CAP_OR_SHARE_COUNT"}
    return {key: ValuationMetric(reason=reason, unit="PERCENT" if "yield" in key else "MULTIPLE")
            for key, reason in reasons.items()}


def _context(history, sector_id, policy):
    # Recompute only from eligible periods; service.analysis may contain future
    # periods and must never be used as a shortcut for valuation conditioning.
    analysis = analyze_fundamentals(history)
    growth, profit, cash, capital = analysis.growth, analysis.profitability, analysis.cashflow, analysis.balance_sheet
    rev, pat = number(growth.quarterly_revenue_yoy), number(growth.quarterly_pat_yoy)
    growth_basis = "QUARTER_YOY"
    if rev is None or pat is None:
        rev, pat = number(growth.revenue_1y_growth), number(growth.pat_1y_growth)
        growth_basis = "ANNUAL_YOY"
    growth_ok = rev is not None and pat is not None
    growth_bad = growth_ok and (rev < 0 or pat < 0)
    growing = growth_ok and rev >= policy.healthy_growth and pat >= policy.healthy_growth
    rapid = growth_ok and rev >= policy.rapid_growth and pat >= policy.rapid_growth
    margin = number(profit.pat_margin)
    margin_ok = margin is not None and profit.pat_margin_trend != "UNKNOWN"
    margin_bad = margin_ok and (margin <= 0 or profit.pat_margin_trend == "DETERIORATING")
    margin_healthy = margin_ok and not margin_bad
    cfo, conversion, fcf = number(cash.cfo), number(cash.cfo_to_pat), number(cash.free_cash_flow)
    cash_ok = cfo is not None and (cfo <= 0 or (conversion is not None and fcf is not None))
    cash_bad = cash_ok and (cfo <= 0 or conversion < policy.weak_cash_conversion or fcf < 0)
    cash_healthy = (cash_ok and cfo > 0 and conversion is not None and fcf is not None
                    and conversion >= policy.healthy_cash_conversion and fcf >= 0)
    leverage, interest = number(capital.debt_to_equity), number(capital.interest_coverage)
    equity = number(history.annual[-1].total_equity) if history.annual else None
    impaired_equity = equity is not None and equity <= 0
    capital_ok = impaired_equity or (leverage is not None and interest is not None)
    capital_bad = capital_ok and (impaired_equity or leverage < 0 or
        leverage >= policy.stressed_leverage or interest < policy.stressed_interest_coverage)
    capital_healthy = (capital_ok and not impaired_equity and 0 <= leverage <= policy.healthy_leverage
                       and interest >= policy.healthy_interest_coverage)
    context = {
        "growth_quality": {"available": growth_ok, "basis": growth_basis, "revenue_growth": rev,
            "pat_growth": pat, "healthy": bool(growing), "rapid": bool(rapid), "deteriorating": bool(growth_bad)},
        "profitability_quality": {"available": margin_ok, "pat_margin": margin,
            "margin_trend": profit.pat_margin_trend, "healthy": bool(margin_healthy), "weak": bool(margin_bad)},
        "cashflow_quality": {"available": cash_ok, "cfo": cfo, "cfo_to_pat": conversion,
            "free_cash_flow": fcf, "healthy": bool(cash_healthy), "weak": bool(cash_bad)},
        "capital_quality": {"available": capital_ok, "debt_to_equity": leverage,
            "interest_coverage": interest, "equity_impaired": impaired_equity,
            "healthy": bool(capital_healthy), "weak": bool(capital_bad)},
        "peer_context": {"status": "UNAVAILABLE", "reason": "UNKNOWN_SECTOR" if sector_id == "UNKNOWN"
            else "NO_VERIFIED_PEER_DATASET", "minimum_valid_peers": policy.min_peer_count, "valid_peer_count": 0},
        "historical_context": {"status": "UNAVAILABLE", "reason": "NO_POINT_IN_TIME_VALUATION_HISTORY"},
    }
    growth_periods = (history.quarterly[-5::4] if growth_basis == "QUARTER_YOY" else history.annual[-2:])
    context["growth_quality"]["periods"] = [p.period for p in growth_periods]
    for key in ("profitability_quality", "cashflow_quality", "capital_quality"):
        context[key]["basis"] = "ANNUAL_REPORTED"
        context[key]["period"] = history.annual[-1].period if history.annual else None
        context[key]["available_at"] = (utc(history.annual[-1].metadata["available_at"]).isoformat()
                                          if history.annual else None)
    context["cashflow_quality"]["monetary_unit"] = (history.annual[-1].metadata.get("monetary_unit", "UNSPECIFIED")
                                                      if history.annual else None)
    return context


def _interpret(pe, context, policy):
    growth, profit, cash, capital = (context[key] for key in
        ("growth_quality", "profitability_quality", "cashflow_quality", "capital_quality"))
    available = sum(c["available"] for c in (growth, profit, cash, capital))
    trap = pe <= policy.low_pe and growth["deteriorating"] and (cash["weak"] or capital["weak"])
    premium = growth["rapid"] and profit["healthy"] and cash["healthy"] and capital["healthy"]
    weaknesses = sum((growth["deteriorating"], profit["weak"], cash["weak"], capital["weak"]))
    if available < policy.min_context_dimensions:
        state = ValuationState.UNAVAILABLE
    elif trap:
        state = ValuationState.VALUE_TRAP_RISK
    elif pe >= policy.extreme_pe:
        state = ValuationState.EXTREME_EXPECTATIONS
    elif pe > policy.reasonable_pe and premium:
        state = ValuationState.PREMIUM_JUSTIFIED
    elif pe > policy.reasonable_pe and (weaknesses >= 2 or pe > policy.demanding_pe):
        state = ValuationState.STRETCHED
    elif pe <= policy.reasonable_pe and growth["healthy"] and weaknesses == 0 and (cash["healthy"] or capital["healthy"]):
        state = ValuationState.REASONABLE
    else:
        state = ValuationState.MIXED_CONTEXT
    return state, {
        "expectations_level": "EXTREME" if pe >= policy.extreme_pe else "PREMIUM" if pe > policy.reasonable_pe else "MODERATE",
        "premium_justification": "SUPPORTED" if premium else "NOT_ESTABLISHED",
        "value_trap_risk": "EVIDENCE_PRESENT" if trap else "NOT_ESTABLISHED",
        "context_dimensions_available": available,
        "execution_authority": False,
    }


def analyze_valuation(inputs, *, policy=POLICY):
    now = utc(inputs.evaluation_time)
    if inputs.mode not in {"LIVE", "HISTORICAL_REPLAY"}:
        raise ValueError("Unsupported valuation mode")
    metrics = empty_metrics()
    result = ValuationAnalysis(inputs.symbol, now, metrics=metrics,
        context={"peer_context": {"status": "UNAVAILABLE", "reason": "UNKNOWN_SECTOR" if inputs.sector_id == "UNKNOWN"
                                 else "NO_VERIFIED_PEER_DATASET"},
                 "historical_context": {"status": "UNAVAILABLE", "reason": "NO_POINT_IN_TIME_VALUATION_HISTORY"}})
    if inputs.mode == "HISTORICAL_REPLAY":
        return replace(result, unavailable_reasons=("HISTORICAL_AS_OF_FUNDAMENTALS_UNAVAILABLE",))
    try:
        price = valid_price(inputs.price, now, policy)
        result = replace(result, price=price)
        history = eligible_history(inputs.history, inputs.symbol, now, policy)
    except ValueError as error:
        return replace(result, unavailable_reasons=(str(error),))
    eps, basis, periods, warnings = earnings_denominator(history, policy)
    company_type, type_reason = company_policy_eligibility(history, now)
    # Never run industrial capital/cash-flow interpretation for unsupported types.
    context = _context(history, inputs.sector_id, policy) if type_reason is None else result.context
    result = replace(result, context=context, source=history.source,
        fundamentals_as_of=history.source_timestamp, warnings=warnings,
        company_type=company_type, company_type_source=history.company_type_source,
        company_type_available_at=history.company_type_available_at,
        decision_ineligibility_reasons=(type_reason,) if type_reason else ())
    if eps is None:
        return replace(result, unavailable_reasons=result.decision_ineligibility_reasons + ("NO_VALID_EARNINGS_DENOMINATOR",))
    comparability = share_basis_comparability(price, basis, periods, now)
    if comparability["verified"]:
        warnings = tuple(w for w in warnings if w != "POST_FILING_CORPORATE_ACTION_ADJUSTMENTS_UNVERIFIED")
    warnings += eps_scope_warnings(periods[-1].metadata.get("eps_scope"))
    reasons = result.decision_ineligibility_reasons + (() if comparability["verified"] else (SHARE_BASIS_UNVERIFIED,))
    result = replace(result, warnings=warnings, share_basis_comparability=comparability,
                     decision_ineligibility_reasons=reasons)
    metric_args = dict(basis=basis, denominator=eps, periods=tuple(p.period for p in periods),
        period_start=periods[0].metadata["period_start"], period_end=periods[-1].metadata["period_end"],
        eps_kind=periods[-1].metadata.get("eps_kind"), eps_scope=periods[-1].metadata.get("eps_scope"),
        available_at=max(utc(p.metadata["available_at"]) for p in periods),
        sources=tuple(sorted({p.metadata["source_url"] for p in periods})))
    if eps <= 0:
        metrics["pe"] = ValuationMetric(status="NOT_MEANINGFUL", reason="NON_POSITIVE_EPS", **metric_args)
        metrics["earnings_yield"] = ValuationMetric(status="NOT_MEANINGFUL", unit="PERCENT",
            reason="NON_POSITIVE_EPS", **metric_args)
        return replace(result, unavailable_reasons=("NON_POSITIVE_EPS",))
    pe, earnings_yield = price.value / eps, eps / price.value * 100
    if number(pe) is None or number(earnings_yield) is None:
        return replace(result, unavailable_reasons=("NON_FINITE_VALUATION_RATIO",))
    metrics["pe"] = ValuationMetric("AVAILABLE", pe, **metric_args)
    metrics["earnings_yield"] = ValuationMetric("AVAILABLE", earnings_yield, unit="PERCENT", **metric_args)
    metric_coverage = sum(weight for key, weight in METRIC_WEIGHTS.items() if metrics[key].status == "AVAILABLE")
    if type_reason:
        return replace(result, coverage=round(policy.metric_coverage_weight * metric_coverage, 2),
                       unavailable_reasons=reasons)
    state, interpretation = _interpret(pe, context, policy)
    coverage = policy.metric_coverage_weight * metric_coverage + policy.context_coverage_weight * (
        interpretation["context_dimensions_available"] / 4 * 100)
    # Reciprocal earnings yield is the same evidence as P/E, never a second vote.
    confidence = coverage * (policy.annual_confidence_factor if basis == "ANNUAL_REPORTED_FALLBACK"
                             else policy.ttm_confidence_factor)
    if state == ValuationState.UNAVAILABLE:
        reasons += ("INSUFFICIENT_BUSINESS_CONTEXT",)
    eligible = not reasons and state != ValuationState.UNAVAILABLE
    return replace(result, state=state, score=STATE_SCORES.get(state.value) if eligible else None,
        decision_eligible=eligible, decision_ineligibility_reasons=reasons,
        confidence=round(confidence, 2) if eligible else 0., coverage=round(coverage, 2),
        interpretation=interpretation, warnings=warnings + ("HEURISTIC_POLICY_NOT_CALIBRATED",),
        unavailable_reasons=reasons)
