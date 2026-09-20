from dataclasses import replace



def sector_evidence(record, *, observed_at=None, available_at=None):
    """One SECTOR_RS owner: stock vs sector supplies the existing score.

    Sector vs market is explanatory context inside that family, with ZERO
    additive coefficient and no extra confidence/coverage. Missing stock-vs-
    sector evidence is not rescued by a strong sector benchmark. This preserves
    Discovery V1's weights and baseline score semantics exactly.
    """
    from app.discovery.evidence import rs_evidence
    from app.discovery.models import EvidenceFamily
    evidence = rs_evidence(record.get("sector_rs"), EvidenceFamily.SECTOR_RS,
                           observed_at=observed_at, available_at=available_at)
    rotation = record.get("sector_rotation")
    if not isinstance(rotation, dict):
        return evidence
    return replace(evidence, details={**evidence.details,
        "sector_rotation": rotation, "rotation_directional_weight": 0.0,
        "rotation_role": "CONTEXT_ONLY_STOCK_VS_SECTOR_REMAINS_SCORE_OWNER"})
