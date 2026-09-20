from collections import Counter, defaultdict
from dataclasses import replace
from collections.abc import Mapping
import re

from .models import UniverseInstrument, utc_time


def filter_instruments(snapshot, evaluation_time, *, exclude_etfs=True):
    """NSE EQ policy. Unclassified EQ-series funds remain a disclosed limitation."""
    groups = defaultdict(list)
    rejected = Counter(snapshot.rejected_reasons)
    for item in snapshot.instruments:
        reason = None
        if (not isinstance(item, UniverseInstrument)
                or any(not isinstance(getattr(item, key), str) for key in
                       ("symbol", "exchange", "trading_symbol", "provider"))
                or any(getattr(item, key) is not None and not isinstance(getattr(item, key), str)
                       for key in ("series", "instrument_type"))
                or not isinstance(item.metadata, Mapping)
                or (item.active is not None and not isinstance(item.active, bool))):
            rejected["MALFORMED_INSTRUMENT"] += 1
            continue
        symbol = item.symbol.strip().upper()
        exchange, series = item.exchange.strip().upper(), (item.series or "").upper()
        kind = (item.instrument_type or "").upper()
        try:
            observed, available = utc_time(item.observed_at), utc_time(item.available_at)
            if observed > available or available > evaluation_time:
                reason = "INVALID_OR_FUTURE_AVAILABILITY"
        except (ValueError, TypeError):
            reason = "INVALID_AVAILABILITY"
        if not reason:
            if not re.fullmatch(r"[A-Z0-9][A-Z0-9&.-]*", symbol):
                reason = "MALFORMED_SYMBOL"
            elif exchange != "NSE":
                reason = "NON_NSE"
            elif item.active is False:
                reason = "INACTIVE"
            elif item.metadata.get("expiry"):
                reason = "DERIVATIVE_EXPIRY"
            elif kind in {"ETF", "ETN", "MUTUALFUND", "MF"}:
                reason = "ETF_OR_FUND_EXCLUDED" if exclude_etfs else None
            elif kind not in {"", "EQ", "EQUITY", "CASH", "STK"}:
                reason = "NON_EQUITY_TYPE"
            if not reason and (series != "EQ" or item.trading_symbol.upper() != symbol + "-EQ"):
                reason = "NON_EQ_SERIES"
            # An exclusion rule, not a claim to have authoritative fund metadata.
            if not reason and exclude_etfs and re.search(r"ETF|BEES$", symbol):
                reason = "ETF_NAMING_EXCLUSION"
        if reason:
            rejected[reason] += 1
        else:
            groups[(exchange, symbol)].append(replace(item, symbol=symbol, exchange=exchange))
    selected = []
    for key in sorted(groups):
        items = groups[key]
        if any(item != items[0] for item in items[1:]):
            rejected["CONFLICTING_INSTRUMENT_IDENTITY"] += len(items)
            continue
        selected.append(items[0])
        rejected["DUPLICATE_IDENTICAL"] += len(items) - 1
    return tuple(selected), {key: value for key, value in sorted(rejected.items()) if value}


def select_symbols(instruments, controls):
    included, excluded = set(controls.include_symbols), set(controls.exclude_symbols)
    selected = [item for item in instruments
                if (not included or item.symbol in included) and item.symbol not in excluded]
    selected.sort(key=lambda item: item.symbol)
    return tuple(selected[:controls.max_symbols]), {
        "selection_filtered_count": len(instruments) - len(selected),
        "deferred_count": max(0, len(selected) - controls.max_symbols),
        "include_not_found": sorted(included - {item.symbol for item in instruments}),
    }
