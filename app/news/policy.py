"""Versioned heuristics, not calibrated alpha or publisher accuracy percentages."""
from app.news.models import CATEGORIES

POLICY_VERSION = "news-v1.0-structured-conservative"
# category, economic direction, maximum useful age in days, permitted horizons
EFFECTS = {
    "OPERATIONS_HALTED": ("OPERATIONAL_DISRUPTION", -1, 30, ("SHORT_TERM", "MEDIUM_TERM")),
    "OPERATIONS_RESUMED": ("OPERATIONAL_DISRUPTION", 1, 30, ("SHORT_TERM", "MEDIUM_TERM")),
    "CREDIT_UPGRADE": ("RATING_CREDIT", 1, 90, ("SHORT_TERM", "MEDIUM_TERM", "LONG_TERM")),
    "CREDIT_DOWNGRADE": ("RATING_CREDIT", -1, 90, ("SHORT_TERM", "MEDIUM_TERM", "LONG_TERM")),
    "CUSTOMER_CONTRACT_TERMINATED": ("CUSTOMER_SUPPLIER", -1, 90, ("SHORT_TERM", "MEDIUM_TERM")),
    "VERIFIED_NO_ECONOMIC_CHANGE": ("OTHER", 0, 7, ("SHORT_TERM",)),
}
MATERIALITY = {"SMALL": .25, "MODERATE": .5, "HIGH": 1.0}
# Trust caps in confidence only; not probabilities and not applied again to score.
TRUST_CAP = {"PRIMARY": 100.0, "ESTABLISHED": 75.0, "SECONDARY": 50.0, "UNKNOWN": 0.0}
CATEGORY_SUPPORT = {c: {"representable": True, "detectable": "STRUCTURED_METADATA_ONLY",
                        "directionally_scorable": any(v[0] == c and v[1] != 0 for v in EFFECTS.values())}
                    for c in CATEGORIES}


def interpretation(claim, age_days):
    effect = EFFECTS.get(claim.effect)
    if not effect or effect[0] != claim.category or not claim.fact_basis:
        return None, "UNSUPPORTED_INTERPRETATION"
    if claim.materiality not in MATERIALITY or not claim.materiality_basis:
        return None, "MATERIALITY_UNSUPPORTED"
    direction, lifetime, allowed = effect[1:]
    if age_days >= lifetime:
        return None, "STALE"
    horizons = tuple(h for h in claim.horizons if h in allowed)
    if not horizons:
        return None, "NO_SUPPORTED_HORIZON"
    freshness = max(0.0, 1.0 - age_days / lifetime)
    return {"direction": direction, "materiality": MATERIALITY[claim.materiality],
            "freshness": freshness, "lifetime_days": lifetime, "horizons": horizons,
            "strength": direction * MATERIALITY[claim.materiality] * freshness}, None
