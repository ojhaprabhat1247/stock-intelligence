import pytest
from app.technical_v2.models import Evidence, Family, aggregate


def item(family=Family.TREND_STRUCTURE,**changes):
    data=dict(family=family,state="UPTREND",score=80.,quality=70.,confidence=80.,coverage=100.,
        interval="1d",as_of="2026-09-15",available_at="2026-09-15",source_window=("a","b"),owner_facts=("ema_alignment",))
    return Evidence(**(data|changes))


def test_reserved_family_weight_and_serialization():
    result=aggregate([item()])
    assert result["score"] == pytest.approx(57.2)
    assert result["confidence"] == 24
    assert result["coverage"] == 30
    assert item().as_dict()["direction"] == "BULLISH"


def test_reused_evidence_cannot_inflate_coverage():
    with pytest.raises(ValueError,match="ownership"):
        aggregate([item(),item(Family.MOMENTUM_ACCELERATION)])
    with pytest.raises(ValueError,match="ownership"):
        aggregate([item(),item()])


def test_references_are_not_votes():
    a=aggregate([item()]); b=aggregate([item(references=("rvol","rs"))])
    assert a==b


def test_unavailable_is_not_fake_neutral():
    with pytest.raises(ValueError):
        item(state="UNAVAILABLE",score=50.)
