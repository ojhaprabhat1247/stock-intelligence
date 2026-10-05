"""Adapters from the persistent archive into the existing replay contracts.

Features only: the returned FeatureArchive has no outcome capability. Labels
must use a separately constructed OutcomeStore (app.backtesting.labels).
"""
from dataclasses import asdict
import json

from app.backtesting.archives import ArchiveError, FeatureArchive
from app.backtesting.models import canonical
from app.backtesting.storage import bar_archive_payload
from .corporate_actions import CorporateActionLedger, SHARE_COUNT_ACTIONS
from .fundamental_archive import FundamentalArchive
from .market_archive import MarketArchive
from .models import Reason
from .sector_archive import SectorArchive
from .universe_archive import UniverseArchive


def _feature_inputs(store, symbols, *, benchmarks=("^NSEI",), bar_source=None, fundamental_source=None,
                    reporting_basis=None, sectors_until=None, sectors_scheme=None):
    symbols = sorted({s.strip().upper() for s in symbols})
    sectors = (SectorArchive(store).feature_payloads(symbols, until=sectors_until, scheme=sectors_scheme)
               if sectors_until else ())
    market, bars = MarketArchive(store), []
    for symbol in sorted(set(symbols) | set(benchmarks) | {p["benchmark"] for p in sectors}):
        try:
            bars.append(market.to_bar_archive(symbol, source=bar_source))
        except ArchiveError as error:
            if str(error) != Reason.BARS_UNAVAILABLE:
                raise
    fundamentals = FundamentalArchive(store)
    histories = [h for h in (fundamentals.to_fundamental_history(s, reporting_basis=reporting_basis,
                 source=fundamental_source) for s in symbols) if h is not None]
    return tuple(bars), histories, tuple(sectors)


def build_feature_archive(store, symbols, **options):
    bars, histories, sectors = _feature_inputs(store, symbols, **options)
    return FeatureArchive(bars, fundamentals=histories, sectors=sectors)


def feature_bundle(store, symbols, **options):
    """JSON-ready --features bundle for app.backtesting.runner; vintaged bars reload as VintagedBarArchive."""
    bars, histories, sectors = _feature_inputs(store, symbols, **options)
    return {"bars": [bar_archive_payload(b) for b in bars],
            "fundamentals": [json.loads(canonical(asdict(h))) for h in histories],
            "sectors": [json.loads(canonical(s)) for s in sectors]}


def membership_snapshots(store, universe_id, *, until):
    return UniverseArchive(store).membership_snapshots(universe_id, until=until)


def archive_status(store, symbols, at, *, universe_id=None, reporting_basis=None, sector_scheme=None):
    """Explicit per-channel readiness at T. Missing data is a reason, not neutral."""
    market, fundamentals = MarketArchive(store), FundamentalArchive(store)
    ledger, sectors = CorporateActionLedger(store), SectorArchive(store)
    status = {}
    for symbol in sorted({s.strip().upper() for s in symbols}):
        versions = market.versions(symbol)
        channels = {"bars": "VERIFIED_POINT_IN_TIME" if market.latest_as_of(symbol, at)
                    else Reason.BARS_UNVERIFIED if versions else Reason.BARS_UNAVAILABLE}
        try:
            fundamentals.select_as_of(symbol, at, reporting_basis=reporting_basis)
            channels["fundamentals"] = "VERIFIED_POINT_IN_TIME"
        except ArchiveError as error:
            channels["fundamentals"] = str(error)
        dates = [v.event_date() for v in versions]
        actions = [e for e in ledger.events(symbol) if e.action_type in SHARE_COUNT_ACTIONS
                   and dates and dates[0] < e.ex_date <= dates[-1]]
        if not actions:
            channels["corporate_actions"] = "NONE_RECORDED_IN_BAR_RANGE"
        else:
            try:
                ledger.adjustment_factor(symbol, at, after=dates[0], through=dates[-1])
                channels["corporate_actions"] = "VERIFIED_RECONCILIATION"
            except ArchiveError as error:
                channels["corporate_actions"] = str(error)
        try:
            sector = sectors.classification_as_of(symbol, at, scheme=sector_scheme)
            channels["sector"] = "VERIFIED_POINT_IN_TIME" if sector.benchmark else "VERIFIED_SECTOR_BENCHMARK_UNVERIFIED"
        except ArchiveError as error:
            channels["sector"] = str(error)
        status[symbol] = channels
    if universe_id is not None:
        try:
            UniverseArchive(store).snapshot_as_of(universe_id, at)
            status["*universe"] = "VERIFIED_POINT_IN_TIME"
        except ArchiveError as error:
            status["*universe"] = str(error)
    return status
