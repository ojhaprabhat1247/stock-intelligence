"""Pure, caller-owned universe selection. No implicit cursor or persistence."""
from bisect import bisect_right
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from typing import Mapping, Protocol


SELECTION_VERSION = "universe-selection-v1"


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class SelectionCursor:
    pool_version: str
    offset: int = 0
    completed_cycles: int = 0
    last_key: str | None = None
    selection_version: str = SELECTION_VERSION

    def __post_init__(self):
        if self.selection_version != SELECTION_VERSION:
            raise ValueError("Unsupported selection cursor version")
        if not isinstance(self.pool_version, str) or not self.pool_version:
            raise ValueError("Cursor requires pool_version")
        for value in (self.offset, self.completed_cycles):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("Cursor positions must be nonnegative integers")
        if self.last_key is not None and not isinstance(self.last_key, str):
            raise ValueError("Cursor last_key must be a string")


@dataclass(frozen=True)
class SelectionContext:
    universe_version: str
    cursor: SelectionCursor | Mapping | None = None
    seed: str = "stock-intelligence-v1"

    def __post_init__(self):
        if not isinstance(self.seed, str) or not isinstance(self.universe_version, str):
            raise ValueError("Selection seed and universe version must be strings")


class UniverseSelectionStrategy(Protocol):
    def select(self, instruments, context: SelectionContext, limit: int) -> tuple: ...


def _prepare(instruments, limit):
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("Selection limit must be a positive integer")
    items = tuple(instruments)
    if len({item.symbol for item in items}) != len(items):
        raise ValueError("Selection requires unique eligible symbols")
    return items


class AlphabeticalSelection:
    def select(self, instruments, context, limit):
        if context.cursor is not None:
            raise ValueError("ALPHABETICAL does not accept a rotating cursor")
        items = sorted(_prepare(instruments, limit), key=lambda item: item.symbol)
        selected = tuple(items[:limit])
        return selected, {
            "selection_strategy": "ALPHABETICAL", "selection_version": SELECTION_VERSION,
            "cursor": None, "current_batch": None, "next_cursor": None,
            "selected_count": len(selected), "total_eligible_count": len(items),
            "universe_coverage_progress": None,
        }


class RotatingBatchSelection:
    """Traverse stable SHA256 order in a ring; hash is a tie-break, not a score.

    A changed universe/filter/seed rebases after last_key and resets cycle
    accounting. Stable ordering lets membership churn preserve forward motion.
    Caller must pass next_cursor to advance; constructing a strategy stores nothing.
    """
    def select(self, instruments, context, limit):
        items = _prepare(instruments, limit)
        def key(item):
            return sha256((context.seed + "\0" + item.symbol).encode()).hexdigest() + ":" + item.symbol
        ordered = sorted(items, key=key)
        keys = [key(item) for item in ordered]
        pool_version = _digest([SELECTION_VERSION, context.universe_version, context.seed, keys])
        supplied = context.cursor
        if isinstance(supplied, Mapping):
            supplied = SelectionCursor(**supplied)
        if supplied is not None and not isinstance(supplied, SelectionCursor):
            raise ValueError("Invalid selection cursor")
        changed = supplied is not None and supplied.pool_version != pool_version
        n = len(ordered)
        if changed:
            offset = bisect_right(keys, supplied.last_key) % n if n and supplied.last_key else 0
            cursor = SelectionCursor(pool_version, offset, last_key=supplied.last_key)
        else:
            cursor = supplied or SelectionCursor(pool_version)
        if cursor.offset >= max(n, 1):
            raise ValueError("Cursor offset outside unchanged selection pool")
        count = min(limit, n)
        selected = tuple(ordered[(cursor.offset + i) % n] for i in range(count))
        end = cursor.offset + count
        next_cursor = SelectionCursor(pool_version, end % n if n else 0,
            cursor.completed_cycles + (end // n if n else 0),
            key(selected[-1]) if selected else cursor.last_key)
        # Offset describes a traversal position, never successful analysis coverage.
        return selected, {
            "selection_strategy": "ROTATING_BATCH", "selection_version": SELECTION_VERSION,
            "selection_seed": context.seed, "cursor": asdict(cursor),
            "current_batch": {"start_offset": cursor.offset, "count": count,
                              "crosses_boundary": bool(n and end >= n)},
            "next_cursor": asdict(next_cursor), "cursor_rebased": changed,
            "cursor_rebase_reason": "SELECTION_POOL_CHANGED" if changed else None,
            "selected_count": count, "total_eligible_count": n,
            "universe_coverage_progress": {
                "basis": "TRAVERSAL_POSITION_NOT_SUCCESSFUL_ANALYSIS",
                "completed_cycles": next_cursor.completed_cycles,
                "next_offset": next_cursor.offset,
                "position_percent": next_cursor.offset / n * 100 if n else 0.0,
            },
            "cursor_persistence": "CALLER_OWNED_PASS_NEXT_CURSOR_TO_ADVANCE",
        }


def select_universe(instruments, controls, *, universe_version, strategy="ROTATING_BATCH",
                    cursor=None, seed="stock-intelligence-v1"):
    """Eligibility -> include -> exclude -> strategy -> max_symbols cap."""
    items = tuple(instruments)
    included, excluded = set(controls.include_symbols), set(controls.exclude_symbols)
    pool = tuple(item for item in items
                 if (not included or item.symbol in included) and item.symbol not in excluded)
    if isinstance(strategy, str):
        strategies = {"ALPHABETICAL": AlphabeticalSelection, "ROTATING_BATCH": RotatingBatchSelection}
        if strategy not in strategies:
            raise ValueError("Unsupported universe selection strategy")
        strategy = strategies[strategy]()
    selected, metadata = strategy.select(pool, SelectionContext(universe_version, cursor, seed),
                                         controls.max_symbols)
    selected = tuple(selected)
    by_symbol = {item.symbol: item for item in pool}
    if (len(selected) > controls.max_symbols or len({item.symbol for item in selected}) != len(selected)
            or any(by_symbol.get(item.symbol) != item for item in selected)):
        raise ValueError("Selection strategy violated eligible pool or cap")
    return selected, {**metadata, "selected_count": len(selected), "total_eligible_count": len(pool),
        "selection_filtered_count": len(items) - len(pool),
        "deferred_count": len(pool) - len(selected),
        "include_not_found": sorted(included - {item.symbol for item in items})}
