from dataclasses import dataclass


ENGINE_VERSION = "valuation-context-v1.0"
POLICY_VERSION = "valuation-heuristic-v1.0"
SCHEMA_VERSION = "valuation-v1"


@dataclass(frozen=True)
class ValuationPolicy:
    low_pe: float = 15.0
    reasonable_pe: float = 30.0
    demanding_pe: float = 60.0
    extreme_pe: float = 100.0
    rapid_growth: float = 20.0
    healthy_growth: float = 10.0
    max_annual_age_days: int = 550
    max_quarter_age_days: int = 200
    max_price_age_days: int = 7
    min_context_dimensions: int = 2
    annual_fallback: bool = True
    min_peer_count: int = 10  # Extension contract only; no peer dataset in V1.
    healthy_cash_conversion: float = .8
    weak_cash_conversion: float = .5
    healthy_leverage: float = 1.
    stressed_leverage: float = 2.
    healthy_interest_coverage: float = 3.
    stressed_interest_coverage: float = 1.5
    metric_coverage_weight: float = .6
    context_coverage_weight: float = .4
    annual_confidence_factor: float = .7
    ttm_confidence_factor: float = .85


POLICY = ValuationPolicy()
METRIC_WEIGHTS = {"pe": 40., "pb": 15., "ev_ebitda": 15., "price_sales": 10., "fcf_yield": 20.}
STATE_SCORES = {"REASONABLE": 65., "PREMIUM_JUSTIFIED": 60., "STRETCHED": 30.,
                "EXTREME_EXPECTATIONS": 20., "VALUE_TRAP_RISK": 20., "MIXED_CONTEXT": 50.}
