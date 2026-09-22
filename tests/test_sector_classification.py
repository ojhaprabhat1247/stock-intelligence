"""Reference records here are synthetic contract fixtures, not production mappings."""
from dataclasses import replace
from datetime import timedelta

import pytest

from app.data.symbol_universe import STOCK_UNIVERSE
from app.data.universe.sectors import (
    ConfiguredSectorProvider, CompositeSectorProvider, ReferenceSectorProvider,
    SectorClassification, classify_symbols, sector_coverage,
)
from tests.test_dynamic_universe import NOW


def reference(symbol="EXAMPLE", sector="IT", source="VERIFIED_TEST_FIXTURE", **changes):
    return replace(SectorClassification(symbol, sector, sector, source, 100., NOW, NOW,
                                        benchmark="^CNXIT"), **changes)


@pytest.mark.parametrize("symbol", sorted(STOCK_UNIVERSE))
def test_existing_project_mapping_preserved(symbol):
    value = ConfiguredSectorProvider().classify(symbol, evaluation_time=NOW)
    assert value.sector_id == STOCK_UNIVERSE[symbol]["sector"]
    assert value.source == "PROJECT_SECTOR_CONFIG" and value.confidence == 100
    assert value.version != "UNAVAILABLE"


def test_explicit_reference_boundary_can_extend_without_changing_config():
    provider = CompositeSectorProvider([ConfiguredSectorProvider(), ReferenceSectorProvider([reference()])])
    assert provider.classify("EXAMPLE", evaluation_time=NOW).sector_id == "IT"
    assert "EXAMPLE" not in STOCK_UNIVERSE


@pytest.mark.parametrize("symbol", ["NEWBANK", "TCS-SOFTWARE", "PHARMACO", "STEEL", "UNKNOWN"])
def test_unknown_never_guessed_from_symbol(symbol):
    provider = CompositeSectorProvider([ConfiguredSectorProvider(), ReferenceSectorProvider([])])
    value = provider.classify(symbol, evaluation_time=NOW)
    assert value.sector_id == "UNKNOWN" and value.confidence == 0 and value.benchmark is None


def test_precedence_conflicts_and_no_merging():
    first = ReferenceSectorProvider([reference(industry=None)])
    second = ReferenceSectorProvider([reference(sector="BANKING", source="SECOND", industry="Banks")])
    provider = CompositeSectorProvider([first, second])
    value = provider.classify("EXAMPLE", evaluation_time=NOW)
    assert value.sector_id == "IT" and value.industry is None
    assert value.conflicts[0]["other_sector_id"] == "BANKING"
    assert value.conflicts[0]["winner_source"] == "VERIFIED_TEST_FIXTURE"
    reversed_provider = CompositeSectorProvider([second, first])
    assert reversed_provider.classify("EXAMPLE", evaluation_time=NOW).sector_id == "BANKING"
    assert provider.version != reversed_provider.version


def test_same_sector_different_industry_conflict_and_agreement():
    first = ReferenceSectorProvider([reference(industry="Software")])
    second = ReferenceSectorProvider([reference(source="SECOND", industry="Hardware")])
    assert len(CompositeSectorProvider([first, second]).classify("EXAMPLE", evaluation_time=NOW).conflicts) == 1
    assert not CompositeSectorProvider([first, first]).classify("EXAMPLE", evaluation_time=NOW).conflicts


def test_version_stable_across_retrieval_times_and_row_order():
    a, b = reference(), reference("SECOND")
    later = NOW + timedelta(days=1)
    left = ReferenceSectorProvider([a, b])
    right = ReferenceSectorProvider([replace(b, observed_at=later, available_at=later),
                                     replace(a, observed_at=later, available_at=later)])
    assert left.version == right.version
    configured = ConfiguredSectorProvider()
    assert configured.classify("TCS", evaluation_time=NOW).version == configured.classify("TCS", evaluation_time=later).version


@pytest.mark.parametrize("changes", [{"sector_id": "BANKING"}, {"industry": "Software"},
    {"source": "OTHER"}, {"confidence": 90.}, {"benchmark": None}, {"sector_name": "Technology"}])
def test_material_change_versions(changes):
    assert ReferenceSectorProvider([reference()]).version != ReferenceSectorProvider([reference(**changes)]).version


def test_coverage_counts_sources_conflicts_and_bounded_audit():
    provider = CompositeSectorProvider([ReferenceSectorProvider([reference()]),
        ReferenceSectorProvider([reference(sector="BANKING", source="SECOND")]), ConfiguredSectorProvider()])
    values, errors = classify_symbols(["EXAMPLE", "TCS", "NEWBANK"], provider, evaluation_time=NOW)
    result = sector_coverage(values.values(), version=provider.version, conflict_limit=0)
    assert not errors
    assert result["mapped_count"] == 2 and result["unknown_count"] == 1
    assert result["coverage_percent"] == pytest.approx(200 / 3)
    assert result["source_breakdown"] == {"PROJECT_SECTOR_CONFIG": 1, "VERIFIED_TEST_FIXTURE": 1}
    assert result["conflict_count"] == 1 and result["conflicts_truncated"] and result["conflicts"] == []
    assert sector_coverage([], version=provider.version)["coverage_percent"] == 0


@pytest.mark.parametrize("factory", [lambda: ConfiguredSectorProvider(),
    lambda: ReferenceSectorProvider([reference("TCS")]),
    lambda: CompositeSectorProvider([ConfiguredSectorProvider()])])
def test_current_timestamps_do_not_establish_historical_validity(factory):
    value = factory().classify("TCS", evaluation_time=NOW, mode="HISTORICAL_REPLAY")
    assert value.sector_id == "UNKNOWN"
    assert value.point_in_time_status == "HISTORICAL_CLASSIFICATION_UNAVAILABLE"


def test_historical_boundary_does_not_call_injected_provider():
    class Forbidden:
        version = "current"
        def classify(self, *args, **kwargs):
            raise AssertionError("Historical classification must not fetch current data")
    values, errors = classify_symbols(["TCS"], Forbidden(), evaluation_time=NOW, mode="HISTORICAL_REPLAY")
    assert not errors and values["TCS"].sector_id == "UNKNOWN"


def test_future_mapping_and_provider_errors_are_audited_without_raw_exception():
    later = NOW + timedelta(days=1)
    future = ReferenceSectorProvider([reference(observed_at=later, available_at=later)])
    values, errors = classify_symbols(["EXAMPLE"], future, evaluation_time=NOW)
    assert values["EXAMPLE"].sector_id == "UNKNOWN" and errors == {"EXAMPLE": "ValueError"}
    combined = CompositeSectorProvider([future, ReferenceSectorProvider([reference()])])
    value = combined.classify("EXAMPLE", evaluation_time=NOW)
    assert value.sector_id == "IT" and value.provider_errors == ("PROVIDER_0:ValueError",)


@pytest.mark.parametrize("changes", [{"source": "UNAVAILABLE"}, {"confidence": float("nan")},
    {"confidence": True}, {"observed_at": None}, {"available_at": NOW - timedelta(days=1)},
    {"sector_id": ""}, {"symbol": " example "}])
def test_invalid_reference_data_fails_closed(changes):
    with pytest.raises(ValueError):
        ReferenceSectorProvider([reference(**changes)])


def test_duplicate_reference_requires_explicit_resolution():
    with pytest.raises(ValueError, match="Duplicate"):
        ReferenceSectorProvider([reference(), reference(sector="BANKING")])


def test_strict_discovery_does_not_replay_current_classification():
    from tests.test_discovery_runner_integration import _record, NOW as discovery_now
    from app.discovery.integration import build_discovery_candidate
    from app.discovery.models import EvidenceFamily
    record = _record()
    record["sector_classification"] = ConfiguredSectorProvider().classify("TCS", evaluation_time=discovery_now).as_dict()
    candidate = build_discovery_candidate(record, evaluation_time=discovery_now, strict_replay=True)
    sector = [e for e in candidate.evidence if e.family == EvidenceFamily.SECTOR_RS]
    assert len(sector) == 1 and sector[0].score is None
