from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from typing import Protocol

from .models import UniverseInstrument, UniverseSnapshot


class UniverseProvider(Protocol):
    source: str

    def load_current(self) -> UniverseSnapshot: ...


def snapshot_version(items) -> str:
    """Version normalized instrument content, not retrieval/provenance clocks.

    Only explicit identity/classification fields participate. Arbitrary provider
    metadata and repeated copies must not change the membership identity.
    """
    fields = ("symbol", "exchange", "trading_symbol", "instrument_type", "series",
              "token", "lot_size", "tick_size", "active", "sector", "industry")
    rows = set()
    for item in items:
        content = {name: getattr(item, name) for name in fields}
        content["name"] = item.metadata.get("name")
        content["expiry"] = item.metadata.get("expiry")
        rows.add(json.dumps(content, sort_keys=True, separators=(",", ":"), allow_nan=False))
    return sha256(("universe-content-v1\n" + "\n".join(sorted(rows))).encode()).hexdigest()


class AngelUniverseProvider:
    source = "ANGEL_INSTRUMENT_MASTER"

    def __init__(self, master=None):
        # Constructor and imports do not download data.
        if master is None:
            from app.data.providers.angel_instrument_master import AngelInstrumentMaster
            master = AngelInstrumentMaster()
        self.master = master

    def load_current(self):
        rows, fetched_at = self.master.snapshot()
        instruments, rejected = [], Counter()
        for row in rows:
            try:
                if not isinstance(row, dict):
                    raise ValueError("Expected an instrument mapping")
                def text(name):
                    value = row.get(name, "")
                    if not isinstance(value, str):
                        raise ValueError(f"Invalid {name}")
                    return value.strip().upper()
                trading, exchange, kind = text("symbol"), text("exch_seg"), text("instrumenttype")
                token = row.get("token", "")
                if isinstance(token, bool) or not isinstance(token, (str, int)):
                    raise ValueError("Invalid token type")
                token = str(token).strip()
                if not trading or not exchange or not token.isdigit() or int(token) <= 0:
                    raise ValueError("Missing/invalid identity")
                base, separator, series = trading.rpartition("-")
                symbol = base if separator else trading
                lot = row.get("lotsize")
                if lot is not None and (isinstance(lot, bool) or not isinstance(lot, (str, int))):
                    raise ValueError("Invalid lot size type")
                lot = int(lot) if lot not in (None, "") else None
                if lot is not None and lot <= 0:
                    raise ValueError("Invalid lot size")
                instruments.append(UniverseInstrument(
                    symbol=symbol, exchange=exchange, trading_symbol=trading,
                    instrument_type=kind or None, series=series if separator else None,
                    token=token, lot_size=lot, provider=self.source,
                    observed_at=fetched_at, available_at=fetched_at,
                    metadata={"name": text("name"), "expiry": text("expiry"),
                              "membership_basis": "CURRENT_MASTER_PRESENCE",
                              "tick_size_status": "PROVIDER_UNITS_NOT_NORMALIZED"},
                ))
            except (TypeError, ValueError, OverflowError):
                rejected["MALFORMED_INSTRUMENT"] += 1
        return UniverseSnapshot(tuple(instruments), self.source, snapshot_version(instruments),
            fetched_at, fetched_at, input_count=len(rows), rejected_reasons=dict(rejected),
            warnings=("Current master does not prove historical membership or active trading status",
                      "Sector/industry and normalized tick size unavailable from this adapter"))


class ConfiguredUniverseProvider:
    """Explicit compatibility fallback; never silently substitutes for a failure."""
    source = "PROJECT_CONFIGURED_UNIVERSE"

    def __init__(self, clock=None):
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def load_current(self):
        from app.data.symbol_universe import STOCK_UNIVERSE
        now = self.clock()
        items = tuple(UniverseInstrument(symbol, config["exchange"], symbol + "-EQ",
            "EQUITY", "EQ", self.source, now, now,
            metadata={"membership_basis": "STATIC_PROJECT_CONFIG"})
            for symbol, config in sorted(STOCK_UNIVERSE.items()))
        return UniverseSnapshot(items, self.source, snapshot_version(items), now, now,
            input_count=len(items), warnings=("Explicit small configured universe; not broad-market coverage",))
