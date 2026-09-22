from collections import Counter
import subprocess
from pathlib import Path

import pytest

from app.analysis.broad_market_scan import run_broad_market_scan
from app.data.universe import ScanControls
from tests.test_dynamic_universe import service, row, NOW
from tests.test_sector_rotation import frame, calendar


class Provider:
    name = 'YAHOO'
    supports_live_data = False

    def __init__(self):
        self.calls = Counter()

    def timestamp_convention(self, interval):
        return 'SESSION_DATE'

    def get_stock_data(self, ticker, **kwargs):
        self.calls[ticker] += 1
        if ticker == 'BAD.NS':
            raise RuntimeError('provider failed token=DO_NOT_EXPOSE')
        return frame(.002, rows=25 if ticker == 'NEWCO.NS' else 160)

    def get_benchmark_data(self, ticker, **kwargs):
        self.calls[ticker] += 1
        return frame(0)


@pytest.fixture
def provider(monkeypatch, calendar):
    value = Provider()
    creations = []
    def factory(name):
        creations.append(name)
        return value
    monkeypatch.setattr('app.data.provider_router.get_market_data_provider', factory)
    value.creations = creations
    return value


def test_end_to_end_broad_failure_new_listing_metadata_and_reuse(provider):
    source = service([row(s) for s in ('TCS', 'NEWCO', 'INFY', 'BAD')])
    pauses = []
    output = run_broad_market_scan(100000, 1, universe_service=source,
        controls=ScanControls(batch_size=2), current_time=NOW, provider='YAHOO', sleep_fn=pauses.append)
    meta = output['universe_metadata']
    assert source.provider.master.calls == 1
    assert provider.creations == ['YAHOO']
    assert provider.calls == Counter({'BAD.NS': 1, 'INFY.NS': 1, 'NEWCO.NS': 1,
                                     'TCS.NS': 1, '^NSEI': 1, '^CNXIT': 1})
    assert meta['requested_count'] == 4
    assert meta['eligible_count'] == 3 and meta['failed_count'] == 1
    assert meta['sector_coverage'] == 50 and meta['sector_benchmark_mapped_count'] == 2
    assert meta['acquisition_request_count'] == 6
    assert pauses.count(.5) == 6 and pauses.count(.25) == 3 and pauses.count(1.) == 1
    assert meta['failed_symbols'] == [{'symbol': 'BAD', 'error_type': 'DataProviderError', 'phase': 'ACQUISITION'}]
    assert meta['acquisition_failed_count'] == 1 and meta['validation_failed_count'] == 0
    assert meta['acquisition_failures'] == meta['failed_symbols']
    assert meta['validation_failures'] == []
    assert 'DO_NOT_EXPOSE' not in str(output)
    records = output['qualified'] + output['watchlist'] + output['rejected']
    assert {r['symbol'] for r in records} == {'INFY', 'TCS', 'NEWCO'}
    new = next(r for r in records if r['symbol'] == 'NEWCO')
    assert new['sector_classification']['sector_id'] == 'UNKNOWN'
    assert new['technical_v2']['technical_score']['coverage'] < 100
    rotation = output['sector_rotation']['sectors'][0]
    assert rotation['sector_id'] == 'IT'
    assert rotation['benchmark_metadata']['sector_benchmark'] == '^CNXIT'
    for r in records:
        if r['symbol'] != 'NEWCO':
            assert r['sector_rotation'] == rotation


def test_failed_benchmark_cached_and_does_not_block_stock(provider):
    def fail(ticker, **kwargs):
        provider.calls[ticker] += 1
        raise RuntimeError('benchmark unavailable')
    provider.get_benchmark_data = fail
    output = run_broad_market_scan(100000, 1, universe_service=service([row('TCS'), row('INFY')]),
                                   current_time=NOW, sleep_fn=lambda _: None)
    assert output['analyzed_count'] == 2
    assert provider.calls['^NSEI'] == provider.calls['^CNXIT'] == 1
    assert output['sector_rotation']['sectors'][0]['state'] == 'UNAVAILABLE'


def test_historical_broad_run_never_fetches_current_universe_or_prices(provider):
    source = service([row('TCS')])
    output = run_broad_market_scan(100000, 1, universe_service=source, current_time=NOW,
                                  evaluation_mode='HISTORICAL_REPLAY', sleep_fn=lambda _: None)
    assert source.provider.master.calls == 0 and not provider.calls
    assert output['universe_metadata']['point_in_time_status'] == 'HISTORICAL_UNIVERSE_UNAVAILABLE'
    assert output['universe_metadata']['requested_count'] == 0


def test_invalid_new_listing_core_is_blocked(provider):
    provider.get_stock_data = lambda **_: frame(rows=5)
    output = run_broad_market_scan(100000, 1, universe_service=service([row('NEWCO')]),
                                   current_time=NOW, sleep_fn=lambda _: None)
    assert output['analyzed_count'] == 0
    assert output['universe_metadata']['failed_count'] == 1
    meta = output['universe_metadata']
    assert meta['acquisition_failed_count'] == 0 and meta['validation_failed_count'] == 1
    assert meta['acquisition_failures'] == []
    assert meta['validation_failures'] == meta['failed_symbols'] == [
        {'symbol': 'NEWCO', 'error_type': 'ValueError', 'phase': 'VALIDATION'}]
    assert output['blocked'][0]['status'] == 'BLOCKED'
    assert output['blocked'][0]['reason'] == 'DATA_BUILD_ERROR'
    assert output['blocked'][0]['error'] == 'ValueError'


def test_valid_symbol_has_no_failure_phase(provider):
    output = run_broad_market_scan(100000, 1, universe_service=service([row('TCS')]),
                                   current_time=NOW, sleep_fn=lambda _: None)
    meta = output['universe_metadata']
    assert output['analyzed_count'] == 1 and output['blocked_count'] == 0
    assert meta['failed_count'] == meta['acquisition_failed_count'] == meta['validation_failed_count'] == 0
    assert meta['failed_symbols'] == meta['acquisition_failures'] == meta['validation_failures'] == []


def test_mixed_failure_phases_and_symbol_order_are_deterministic(provider):
    original = provider.get_stock_data
    provider.get_stock_data = lambda ticker, **kwargs: (frame(rows=5) if ticker == 'NEWCO.NS'
                                                       else original(ticker, **kwargs))
    rows = [row('TCS'), row('NEWCO'), row('BAD')]
    results = [run_broad_market_scan(100000, 1, universe_service=service(items), current_time=NOW,
                                    sleep_fn=lambda _: None) for items in (rows, list(reversed(rows)))]
    for result in results:
        meta = result['universe_metadata']
        assert meta['failed_count'] == 2 and meta['eligible_count'] == 1
        assert meta['acquisition_failed_count'] == meta['validation_failed_count'] == 1
        assert meta['failed_symbols'] == [
            {'symbol': 'BAD', 'error_type': 'DataProviderError', 'phase': 'ACQUISITION'},
            {'symbol': 'NEWCO', 'error_type': 'ValueError', 'phase': 'VALIDATION'}]
        assert meta['acquisition_failures'] == meta['failed_symbols'][:1]
        assert meta['validation_failures'] == meta['failed_symbols'][1:]
        assert 'DO_NOT_EXPOSE' not in str(result)
    assert results[0]['blocked'] == results[1]['blocked']


def test_provider_fallback_is_paced_per_attempt(monkeypatch, provider):
    from app.data.provider_router import route_market_data
    broken = Provider()
    broken.get_stock_data = lambda **_: (_ for _ in ()).throw(RuntimeError('unavailable'))
    calls = []
    route_market_data('TCS.NS', 'NSE', ['ANGEL_ONE', 'YAHOO'], current_time=NOW,
        provider_instances={'ANGEL_ONE': broken, 'YAHOO': provider}, before_request=lambda: calls.append(1))
    assert calls == [1, 1]


def test_accepted_engines_and_lane_policy_unchanged_from_baseline():
    # Explicit baseline protection, independent of current configured values.
    root = Path(__file__).resolve().parents[1]
    paths = ['app/analysis/decision_engine.py', 'app/discovery/engine.py',
             'app/discovery/scoring.py', 'app/technical_v2/engine.py',
             'app/technical_v2/context.py']
    for path in paths:
        baseline = subprocess.check_output(['git', 'show', 'c03237e:' + path], cwd=root)
        assert (root / path).read_bytes().replace(b'\r\n', b'\n') == baseline.replace(b'\r\n', b'\n')


def test_rotating_runner_cursor_full_coverage_and_unknowns_remain_eligible(provider):
    source = service([row(symbol) for symbol in ('TCS', 'INFY', 'NEWCO', 'BAD')])
    controls = ScanControls(max_symbols=2)
    first = run_broad_market_scan(100000, 1, universe_service=source, controls=controls,
        current_time=NOW, sleep_fn=lambda _: None)
    meta = first['universe_metadata']
    second = run_broad_market_scan(100000, 1, universe_service=source, controls=controls,
        selection_cursor=meta['next_cursor'], current_time=NOW, sleep_fn=lambda _: None)
    next_meta = second['universe_metadata']
    assert meta['selection_strategy'] == 'ROTATING_BATCH'
    assert meta['next_cursor'] == next_meta['cursor']
    assert next_meta['next_cursor']['completed_cycles'] == 1
    for output in (first, second):
        metadata = output['universe_metadata']
        assert metadata['universe_sector_coverage']['mapped_count'] == 2
        assert metadata['universe_sector_coverage']['unknown_count'] == 2
        assert metadata['universe_sector_coverage']['coverage_percent'] == 50
        assert metadata['selected_count'] == 2 and metadata['total_eligible_count'] == 4
    assert sum(value['universe_metadata']['failed_count'] for value in (first, second)) == 1
    assert {ticker for ticker in provider.calls if ticker.endswith('.NS')} == {
        'TCS.NS', 'INFY.NS', 'NEWCO.NS', 'BAD.NS'}
    assert all(provider.calls[ticker] == 1 for ticker in ('TCS.NS', 'INFY.NS', 'NEWCO.NS', 'BAD.NS'))


def test_runner_explicit_alphabetical_and_classification_failure_isolated(provider):
    class Broken:
        version = 'fixture'
        def classify(self, symbol, **kwargs):
            if symbol == 'INFY':
                raise RuntimeError('secret-provider-response')
            from app.data.universe.sectors import ConfiguredSectorProvider
            return ConfiguredSectorProvider().classify(symbol, **kwargs)
    output = run_broad_market_scan(100000, 1, universe_service=service([row('TCS'), row('INFY')]),
        controls=ScanControls(max_symbols=1), selection_strategy='ALPHABETICAL', sector_provider=Broken(),
        current_time=NOW, sleep_fn=lambda _: None)
    meta = output['universe_metadata']
    assert meta['selection_strategy'] == 'ALPHABETICAL' and meta['next_cursor'] is None
    assert meta['sector_classification_errors'] == {'INFY': 'RuntimeError'}
    assert meta['unknown_sector_count'] == 1 and meta['universe_sector_coverage']['mapped_count'] == 1
    assert output['analyzed_count'] == 1 and 'secret-provider-response' not in str(output)
