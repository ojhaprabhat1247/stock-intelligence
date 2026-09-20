from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys

import pytest

from app.data.providers.angel_instrument_master import AngelInstrumentMaster
from app.data.universe import AngelUniverseProvider, ConfiguredUniverseProvider, ScanControls, UniverseService
from app.data.universe.filters import select_symbols
from app.data.universe.sectors import ConfiguredSectorProvider


NOW = datetime(2026, 9, 19, 10, tzinfo=timezone.utc)


def row(base="AAA", **changes):
    return {"symbol": base + "-EQ", "name": base, "token": "100", "exch_seg": "NSE",
            "instrumenttype": "", "expiry": "", "lotsize": "1", "tick_size": "5", **changes}


class Master:
    def __init__(self, rows):
        self.rows, self.calls = rows, 0

    def snapshot(self):
        self.calls += 1
        return self.rows, NOW


def service(rows):
    return UniverseService(AngelUniverseProvider(Master(rows)), clock=lambda: NOW)


def test_dynamic_nse_eq_symbols_and_provenance():
    result = service([row("ZZZ"), row("AAA", token="123")]).load()
    assert [item.symbol for item in result.instruments] == ["AAA", "ZZZ"]
    item = result.instruments[0]
    assert (item.exchange, item.series, item.trading_symbol, item.token) == ("NSE", "EQ", "AAA-EQ", "123")
    assert item.provider == result.source == "ANGEL_INSTRUMENT_MASTER"
    assert item.observed_at == item.available_at == NOW
    assert item.tick_size is item.sector is item.industry is item.active is None
    assert result.point_in_time_status == "CURRENT_ONLY_NOT_SURVIVORSHIP_FREE"


@pytest.mark.parametrize("changes,reason", [
    ({"exch_seg": "NFO", "instrumenttype": "FUTSTK"}, "NON_NSE"),
    ({"instrumenttype": "OPTSTK"}, "NON_EQUITY_TYPE"),
    ({"expiry": "30SEP2026"}, "DERIVATIVE_EXPIRY"),
    ({"symbol": "Nifty 50", "instrumenttype": "AMXIDX"}, "MALFORMED_SYMBOL"),
    ({"instrumenttype": "BOND"}, "NON_EQUITY_TYPE"),
    ({"symbol": "AAA-N1"}, "NON_EQ_SERIES"),
    ({"symbol": "AAA-BE"}, "NON_EQ_SERIES"),
    ({"instrumenttype": "ETF"}, "ETF_OR_FUND_EXCLUDED"),
    ({"symbol": "NIFTYBEES-EQ"}, "ETF_NAMING_EXCLUSION"),
    ({"symbol": "ABCETF-EQ"}, "ETF_NAMING_EXCLUSION"),
    ({"token": ""}, "MALFORMED_INSTRUMENT"),
    ({"lotsize": "bad"}, "MALFORMED_INSTRUMENT"),
])
def test_non_equities_and_bad_rows_are_audited(changes, reason):
    result = service([row(), row("BAD", **changes)]).load()
    assert [item.symbol for item in result.instruments] == ["AAA"]
    assert result.rejected_reasons[reason] == 1


def test_etf_policy_is_explicit():
    result = service([row("ABCETF", instrumenttype="ETF")]).load(exclude_etfs=False)
    assert len(result.instruments) == 1


def test_duplicates_identical_collapse_conflicts_fail_closed_and_order_is_stable():
    rows = [row("ZZZ"), row("AAA"), row("AAA"), row("BAD", token="1"), row("BAD", token="2"), None]
    first, second = service(rows).load(), service(list(reversed(rows))).load()
    assert first == second
    assert [item.symbol for item in first.instruments] == ["AAA", "ZZZ"]
    assert first.rejected_reasons == {"CONFLICTING_INSTRUMENT_IDENTITY": 2,
                                      "DUPLICATE_IDENTICAL": 1, "MALFORMED_INSTRUMENT": 1}


def test_selection_include_exclude_and_limit_are_deterministic():
    instruments = service([row(s) for s in ("ZZZ", "AAA", "BBB", "CCC")]).load().instruments
    controls = ScanControls(max_symbols=1, include_symbols=("ccc", "aaa", "bbb", "MISSING"), exclude_symbols=("aaa",))
    selected, metadata = select_symbols(instruments, controls)
    assert [item.symbol for item in selected] == ["BBB"]
    assert metadata == {"selection_filtered_count": 2, "deferred_count": 1, "include_not_found": ["MISSING"]}


@pytest.mark.parametrize("options", [{"max_symbols": 0}, {"max_symbols": 501},
                                     {"min_usable_history": 5}, {"batch_size": 0},
                                     {"include_symbols": "TCS"}, {"request_pause_seconds": float("nan")}])
def test_scan_bounds_reject_invalid_controls(options):
    with pytest.raises(ValueError):
        ScanControls(**options)


def test_historical_dynamic_universe_is_unavailable_without_current_provider_call():
    source = service([row()])
    result = source.load(mode="HISTORICAL_REPLAY", evaluation_time=NOW)
    assert source.provider.master.calls == 0
    assert result.status == "UNAVAILABLE" and not result.instruments
    assert result.point_in_time_status == "HISTORICAL_UNIVERSE_UNAVAILABLE"


@pytest.mark.parametrize("cutoff", [NOW - timedelta(seconds=1), NOW + timedelta(hours=13)])
def test_future_or_stale_membership_fails_closed(cutoff):
    result = service([row()]).load(evaluation_time=cutoff)
    assert result.status == "UNAVAILABLE" and not result.instruments
    assert "STALE_OR_FUTURE" in result.warnings[0]


def test_provider_failure_is_visible_and_does_not_silently_fallback():
    source = service([row()])
    def failed():
        raise RuntimeError("rate limited")
    source.provider.master.snapshot = failed
    result = source.load()
    assert result.status == "UNAVAILABLE" and not result.instruments
    assert result.warnings == ("UNIVERSE_PROVIDER_FAILURE: RuntimeError",)


def test_static_universe_is_explicit_compatible_fallback():
    from app.data.symbol_universe import get_all_symbols, get_stock_config
    result = UniverseService(ConfiguredUniverseProvider(lambda: NOW), clock=lambda: NOW).load()
    assert {item.symbol for item in result.instruments} == set(get_all_symbols())
    assert result.source == "PROJECT_CONFIGURED_UNIVERSE"
    assert get_stock_config("TCS")["sector"] == "IT"
    with pytest.raises(ValueError, match="Unknown stock"):
        get_stock_config("NEWCO")


def test_master_public_snapshot_reuses_cache_and_returns_copy():
    from tests.test_angel_instrument_master import FakeSession
    transport = FakeSession([row()])
    master = AngelInstrumentMaster(session=transport)
    one, first_at = master.snapshot()
    one[0]["symbol"] = "MUTATED-EQ"
    two, second_at = master.snapshot()
    assert transport.calls == 1
    assert first_at == second_at and first_at.tzinfo is not None
    assert two[0]["symbol"] == "AAA-EQ"


def test_sector_classification_uses_project_mapping_only():
    source = ConfiguredSectorProvider()
    mapped = source.classify("TCS", evaluation_time=NOW)
    assert mapped.sector_id == "IT" and mapped.benchmark == "^CNXIT"
    assert mapped.source == "PROJECT_SECTOR_CONFIG" and mapped.confidence == 100
    unknown = source.classify("NEWBANK", evaluation_time=NOW)
    assert unknown.sector_id == "UNKNOWN" and unknown.benchmark is None and unknown.confidence == 0
    assert source.classify("TCS", evaluation_time=NOW, mode="HISTORICAL_REPLAY").sector_id == "UNKNOWN"


def test_imports_do_not_contact_network():
    script = '''
import socket
calls = []
def forbidden(*args, **kwargs):
    calls.append(True)
    raise AssertionError("Network attempted during import")
socket.socket.connect = forbidden
socket.create_connection = forbidden
import app.data.universe
import app.data.universe.sectors
import app.analysis.broad_market_scan
import app.analysis.sector_rotation
assert not calls
print("ok")
'''
    result = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"


@pytest.mark.parametrize('changes', [{'symbol': []}, {'exch_seg': {}}, {'token': True},
                                   {'token': {}}, {'lotsize': 1.5}, {'lotsize': True}])
def test_malformed_provider_fields_preserve_valid_sibling(changes):
    result = service([row('BAD', **changes), row('TCS')]).load()
    assert [item.symbol for item in result.instruments] == ['TCS']
    assert result.rejected_reasons['MALFORMED_INSTRUMENT'] == 1


def test_malformed_typed_instrument_preserves_sibling():
    from app.data.universe.filters import filter_instruments
    valid = service([row('TCS')]).load()
    snapshot = replace(valid, instruments=(replace(valid.instruments[0], symbol=[]), *valid.instruments))
    items, reasons = filter_instruments(snapshot, NOW)
    assert items == valid.instruments
    assert reasons['MALFORMED_INSTRUMENT'] == 1


def test_universe_content_version_ignores_retrieval_time_but_not_freshness():
    source = service([row('TCS'), row('INFY')])
    first = source.load()
    later = NOW + timedelta(hours=1)
    source.provider.master.snapshot = lambda: ([row('INFY'), row('TCS')], later)
    second = source.load(evaluation_time=later)
    assert first.status == second.status == 'AVAILABLE'
    assert first.version == second.version
    assert first.observed_at == first.available_at == NOW
    assert second.observed_at == second.available_at == later
    assert second.instruments[0].observed_at == later
    assert source.load(evaluation_time=NOW).status == 'UNAVAILABLE'
    assert source.load(evaluation_time=later + timedelta(hours=13)).status == 'UNAVAILABLE'


@pytest.mark.parametrize('change', [
    {'symbol': 'OTHER'}, {'exchange': 'BSE'}, {'trading_symbol': 'OTHER-EQ'},
    {'instrument_type': 'ETF'}, {'series': 'BE'}, {'token': '999'},
    {'lot_size': 2}, {'tick_size': .05}, {'active': False},
    {'sector': 'IT'}, {'industry': 'SOFTWARE'},
    {'metadata': {'name': 'RENAMED', 'expiry': ''}},
    {'metadata': {'name': 'TCS', 'expiry': '30SEP2026'}},
])
def test_material_instrument_content_changes_version(change):
    from app.data.universe.providers import snapshot_version
    original = service([row('TCS')]).load().instruments[0]
    assert snapshot_version([original]) != snapshot_version([replace(original, **change)])


def test_version_is_order_duplicate_and_operational_metadata_invariant():
    from app.data.universe.providers import snapshot_version
    a, b = service([row('INFY'), row('TCS')]).load().instruments
    revised_a = replace(a, metadata={**a.metadata, 'retrieved_at': 'later', 'request_id': 'new'})
    assert snapshot_version([a, b]) == snapshot_version([b, revised_a, b])
    assert snapshot_version([a, b]) != snapshot_version([a])


def test_configured_universe_version_is_stable_across_fetches():
    first = ConfiguredUniverseProvider(lambda: NOW).load_current()
    second = ConfiguredUniverseProvider(lambda: NOW + timedelta(hours=1)).load_current()
    assert first.version == second.version
    assert first.observed_at != second.observed_at
