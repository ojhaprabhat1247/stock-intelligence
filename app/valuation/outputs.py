from dataclasses import asdict
from datetime import date, datetime
from enum import Enum

from .models import ValuationState
from .policy import ENGINE_VERSION, POLICY_VERSION, SCHEMA_VERSION


def _plain(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    return value


def valuation_output(analysis):
    output = _plain(asdict(analysis))
    output.update(engine_version=ENGINE_VERSION, policy_version=POLICY_VERSION, schema_version=SCHEMA_VERSION,
        price_as_of=analysis.price.as_of.isoformat() if analysis.price else None,
        execution_authority=False)
    return output


def decision_evidence(analysis):
    available = (analysis.decision_eligible and not analysis.decision_ineligibility_reasons
                 and analysis.state != ValuationState.UNAVAILABLE and analysis.score is not None)
    return {"available": available, "score": analysis.score if available else None, "state": analysis.state.value,
        "confidence": analysis.confidence if available else 0., "veto": False,
        "reasons": list(analysis.decision_ineligibility_reasons or analysis.unavailable_reasons or (analysis.state.value,)),
        "metadata": {"coverage": analysis.coverage, "engine_version": ENGINE_VERSION,
            "policy_version": POLICY_VERSION,
            "decision_eligible": available, "company_type": analysis.company_type.value,
            "evaluation_time": analysis.evaluation_time.isoformat() if analysis.evaluation_time else None,
            "role": "VALUATION_CONTEXT_ONLY", "fundamental_factors": "CONDITIONING_NOT_ADDITIONAL_VOTES"}}
