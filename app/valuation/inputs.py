"""Causal financial selection; no provider calls and no period-end-as-publication shortcut."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from math import isfinite

from app.fundamentals.models import CompanyFinancialType, FinancialPeriod, FundamentalHistory
from .models import PriceReference, ShareBasisReconciliation


SHARE_BASIS_UNVERIFIED = "SHARE_BASIS_OR_CORPORATE_ACTION_RECONCILIATION_UNVERIFIED"


def company_policy_eligibility(history, now):
    """Only a sourced, already available GENERAL classification admits policy."""
    try:
        kind = CompanyFinancialType(history.company_type)
    except (ValueError, TypeError):
        kind = CompanyFinancialType.UNKNOWN
    if kind not in {CompanyFinancialType.GENERAL, CompanyFinancialType.UNKNOWN}:
        return kind, f"SPECIALIZED_VALUATION_POLICY_REQUIRED:{kind.value}"
    if kind == CompanyFinancialType.UNKNOWN:
        return kind, "COMPANY_FINANCIAL_TYPE_UNKNOWN"
    try:
        source = history.company_type_source
        if not isinstance(source, str) or not source.strip() or utc(history.company_type_available_at) > now:
            raise ValueError("Unverified classification")
    except (TypeError, ValueError):
        return kind, "COMPANY_FINANCIAL_TYPE_UNVERIFIED"
    return kind, None


def share_basis_comparability(price, basis, periods, now):
    """Annual eligibility requires explicit price/EPS reconciliation, not a discount.

    Keep V1's verified common-basis TTM contract. An explicit price attestation,
    when supplied for either denominator, must also match and be causal.
    """
    proof = price.share_basis_reconciliation
    ids = {p.metadata.get("eps_comparable_basis") for p in periods}
    basis_id = next(iter(ids)) if len(ids) == 1 else None
    if basis == "TTM_FOUR_QUARTERS" and proof is None:
        return {"verified": True, "basis_id": basis_id, "status": "TTM_VERIFIED_COMMON_BASIS"}
    valid = False
    if isinstance(proof, ShareBasisReconciliation):
        try:
            verified_at, through = utc(proof.available_at), utc(proof.reconciled_through)
            valid = (isinstance(basis_id, str) and bool(basis_id.strip()) and proof.basis_id == basis_id
                and isinstance(proof.source, str) and bool(proof.source.strip())
                and price.as_of <= through <= verified_at <= now
                and max(utc(p.metadata["available_at"]) for p in periods) <= verified_at)
        except (TypeError, ValueError):
            pass
    return {"verified": valid, "basis_id": basis_id,
        "status": "PRICE_EPS_BASIS_RECONCILED" if valid else "UNVERIFIED",
        "reason": None if valid else SHARE_BASIS_UNVERIFIED}


def eps_scope_warnings(scope):
    # Positive allowlist: unknown wording must not silently claim total EPS.
    conventional = {"TOTAL", "ALL_OPERATIONS", "TOTAL_OPERATIONS",
        "BASIC EARNINGS (LOSS) PER SHARE FROM CONTINUING AND DISCONTINUED OPERATIONS",
        "DILUTED EARNINGS (LOSS) PER SHARE FROM CONTINUING AND DISCONTINUED OPERATIONS"}
    return () if str(scope).strip().upper() in conventional else ("EPS_SCOPE_NOT_VERIFIED_ALL_OPERATIONS",)


def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("TIMEZONE_AWARE_TIMESTAMP_REQUIRED")
    return value.astimezone(timezone.utc)


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        return None
    return float(value)


def day(value):
    if isinstance(value, str):
        return date.fromisoformat(value)
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError("EXPLICIT_FINANCIAL_PERIOD_DATES_REQUIRED")
    return value


def valid_price(price, evaluation_time, policy):
    if not isinstance(price, PriceReference) or number(price.value) is None or price.value <= 0:
        raise ValueError("VALID_SCAN_REFERENCE_PRICE_REQUIRED")
    observed, available = utc(price.as_of), utc(price.available_at)
    if not observed <= available <= evaluation_time:
        raise ValueError("PRICE_NOT_AVAILABLE_AS_OF_EVALUATION")
    if evaluation_time - observed > timedelta(days=policy.max_price_age_days):
        raise ValueError("STALE_REFERENCE_PRICE")
    if price.currency != "INR" or not price.source:
        raise ValueError("PRICE_CURRENCY_OR_PROVENANCE_UNSUPPORTED")
    return replace(price, as_of=observed, available_at=available)


def _eligible(periods, now, annual):
    result = []
    for item in periods:
        if not isinstance(item, FinancialPeriod):
            continue
        try:
            meta = item.metadata
            available = utc(meta.get("available_at"))
            start, end = day(meta.get("period_start")), day(meta.get("period_end"))
            if available > now or end > now.date():
                continue
            if (meta.get("availability_basis") not in {"NSE_EXCHANGE_DISCLOSURE", "VERIFIED_PUBLICATION"}
                    or available.date() < end or not meta.get("source_url")
                    or meta.get("currency") != "INR"
                    or meta.get("reporting_basis") not in {"CONSOLIDATED", "STANDALONE"}):
                continue
            days = (end - start).days + 1
            if not ((330 <= days <= 370) if annual else (80 <= days <= 100)):
                continue
            result.append(item)
        except (TypeError, ValueError, AttributeError):
            continue
    result.sort(key=lambda item: day(item.metadata["period_end"]))
    if (len({item.period for item in result}) != len(result)
            or len({day(item.metadata["period_end"]) for item in result}) != len(result)):
        raise ValueError("DUPLICATE_FINANCIAL_PERIOD")
    # Existing growth analyzers assume adjacent observations represent adjacent
    # periods. Use only a contiguous suffix; never bridge a missing quarter/year.
    suffix = []
    for item in reversed(result):
        if suffix and day(item.metadata["period_end"]) + timedelta(days=1) != day(suffix[-1].metadata["period_start"]):
            break
        suffix.append(item)
    return tuple(reversed(suffix))


def eligible_history(history, symbol, now, policy):
    if not isinstance(history, FundamentalHistory) or history.symbol != symbol or not history.source:
        raise ValueError("MATCHING_FINANCIAL_HISTORY_REQUIRED")
    annual = _eligible(history.annual, now, True)
    quarterly = _eligible(history.quarterly, now, False)
    if annual and (now.date() - day(annual[-1].metadata["period_end"])).days > policy.max_annual_age_days:
        annual = ()
    if quarterly and (now.date() - day(quarterly[-1].metadata["period_end"])).days > policy.max_quarter_age_days:
        quarterly = ()
    values = annual + quarterly
    if not values:
        raise ValueError("NO_AS_OF_FINANCIAL_PERIODS")
    if len({p.metadata["reporting_basis"] for p in values}) != 1:
        raise ValueError("INCOMPATIBLE_REPORTING_BASES")
    available = max(utc(p.metadata["available_at"]) for p in values)
    return replace(history, annual=annual, quarterly=quarterly, source_timestamp=available)


def earnings_denominator(history, policy):
    def verified_eps(period):
        meta = period.metadata
        if (meta.get("eps_verified") is not True or meta.get("eps_kind") not in
                {"BASIC", "BASIC_REPORTED", "DILUTED", "DILUTED_REPORTED"} or not meta.get("eps_scope")):
            return None
        return number(period.eps)
    quarters = history.quarterly[-4:]
    ttm_reason = "INCOMPLETE_TTM"
    if len(quarters) == 4:
        eps = [verified_eps(p) for p in quarters]
        basis = {p.metadata.get("eps_comparable_basis") for p in quarters}
        kinds = {(p.metadata.get("eps_kind"), p.metadata.get("eps_scope")) for p in quarters}
        if None in eps:
            ttm_reason = "TTM_EPS_UNAVAILABLE"
        elif len(basis) != 1 or not next(iter(basis)) or len(kinds) != 1:
            ttm_reason = "TTM_EPS_SHARE_BASIS_UNVERIFIED"
        else:
            return sum(eps), "TTM_FOUR_QUARTERS", quarters, ()
    if policy.annual_fallback and history.annual:
        latest = history.annual[-1]
        eps = verified_eps(latest)
        if eps is not None:
            return eps, "ANNUAL_REPORTED_FALLBACK", (latest,), (ttm_reason,
                "ANNUAL_EPS_IS_NOT_TTM", "POST_FILING_CORPORATE_ACTION_ADJUSTMENTS_UNVERIFIED")
    return None, None, (), (ttm_reason, "ANNUAL_EPS_UNAVAILABLE_OR_DISABLED")
