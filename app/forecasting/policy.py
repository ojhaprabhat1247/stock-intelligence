"""All new numerical choices are research policy, not fitted parameters."""
from types import MappingProxyType

ENGINE_VERSION = "forecast-v1.0"
POLICY_VERSION = "forecast-prior-v1.0"
SCHEMA_VERSION = "forecast-schema-v1.0"
# Preserve accepted channel ownership, never consume Decision probabilities.
# LEADERSHIP remains a reserved unavailable budget: V2 derives it from RS.
# A separately versioned policy prevents future Decision edits silently changing
# forecast semantics. Long-term event budget is smaller than short/medium.
WEIGHTS = MappingProxyType({h: MappingProxyType(w) for h, w in {
    "SHORT_TERM": dict(TECHNICAL=.30, MARKET_RS=.20, SECTOR_RS=.15, LEADERSHIP=.15,
        FUNDAMENTAL_QUALITY=.04, FUNDAMENTAL_TRAJECTORY=.05, CASH_FLOW=.02, CATALYST=.07, NEWS=.02, VALUATION=0.),
    "MEDIUM_TERM": dict(TECHNICAL=.18, MARKET_RS=.14, SECTOR_RS=.12, LEADERSHIP=.12,
        FUNDAMENTAL_QUALITY=.12, FUNDAMENTAL_TRAJECTORY=.13, CASH_FLOW=.07, CATALYST=.08, NEWS=.02, VALUATION=.02),
    "LONG_TERM": dict(TECHNICAL=.05, MARKET_RS=.05, SECTOR_RS=.08, LEADERSHIP=.07,
        FUNDAMENTAL_QUALITY=.23, FUNDAMENTAL_TRAJECTORY=.22, CASH_FLOW=.15, CATALYST=.04, NEWS=.01, VALUATION=.10),
}.items()})
HORIZONS = {
    "SHORT_TERM": {"label": "1-4_WEEKS", "sessions": (5, 20), "evaluation_sessions": 20, "min_coverage": 10., "range_min_returns": 20},
    "MEDIUM_TERM": {"label": "1-3_MONTHS", "sessions": (21, 63), "evaluation_sessions": 63, "min_coverage": 15., "range_min_returns": 40},
    "LONG_TERM": {"label": "6-12_MONTHS", "sessions": (126, 252), "evaluation_sessions": 252, "min_coverage": 15., "range_min_returns": 126},
}
BUSINESS = frozenset({"FUNDAMENTAL_QUALITY", "FUNDAMENTAL_TRAJECTORY", "CASH_FLOW"})
CURRENT_ONLY = BUSINESS | {"VALUATION", "SECTOR_RS", "LEADERSHIP"}
MAX_AGE_DAYS = {"TECHNICAL": 7., "MARKET_RS": 7., "SECTOR_RS": 7., "LEADERSHIP": 7.,
    "FUNDAMENTAL_QUALITY": 550., "FUNDAMENTAL_TRAJECTORY": 200., "CASH_FLOW": 550.,
    "VALUATION": 7., "CATALYST": 90., "NEWS": 30.}
MATURITY = .75
CONFLICT_PENALTY = .5
REGIME_FACTORS = {"UPTREND": 1., "TRANSITION": .95, "DOWNTREND": .85, "UNAVAILABLE": .85}
RISK_CONFIDENCE_FACTOR = .9
LIMITED_HISTORY_FACTOR = .8
FULL_HISTORY_RETURNS = 126
PRIOR_SLOPE = 2.
NEUTRAL_MASS = .6
DIRECTIONAL_MASS = .2
NEUTRAL_DECAY = .25
DIRECTIONAL_SHIFT = .30
RANGE_NEUTRAL_SIGMA = .25
RANGE_OUTER_SIGMA = 2.
MAX_HORIZON_LOG_VOLATILITY = 2.
