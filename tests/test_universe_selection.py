from dataclasses import asdict
from math import ceil

import pytest

from app.data.universe import ScanControls
from app.data.universe.filters import select_symbols
from app.data.universe.selection import select_universe, SelectionCursor
from tests.test_dynamic_universe import service, row


def universe(n=11):
    return service([row(f"S{i:03}") for i in range(n)]).load()


def choose(snapshot, limit=3, **kwargs):
    return select_universe(snapshot.instruments, ScanControls(max_symbols=limit),
                           universe_version=snapshot.version, **kwargs)


def symbols(items):
    return [item.symbol for item in items]


def test_alphabetical_compatibility():
    snapshot = universe()
    controls = ScanControls(max_symbols=3, include_symbols=("S001", "S002", "MISSING"), exclude_symbols=("S001",))
    old, old_meta = select_symbols(snapshot.instruments, controls)
    new, meta = select_universe(snapshot.instruments, controls, universe_version=snapshot.version, strategy="ALPHABETICAL")
    assert old == new
    assert all(meta[key] == value for key, value in old_meta.items())
    assert meta["next_cursor"] is None


def test_rotating_is_deterministic_order_independent_non_alphabetical_and_stateless():
    snapshot = universe(40)
    first, meta = choose(snapshot)
    again, again_meta = select_universe(tuple(reversed(snapshot.instruments)), ScanControls(max_symbols=3),
                                      universe_version=snapshot.version)
    assert (first, meta) == (again, again_meta) == choose(snapshot)
    assert symbols(first) != symbols(snapshot.instruments[:3])
    second, next_meta = choose(snapshot, cursor=meta["next_cursor"])
    assert not set(symbols(first)) & set(symbols(second))
    assert next_meta["cursor"]["offset"] == 3
    assert next_meta["next_cursor"]["offset"] == 6
    assert choose(snapshot) == (first, meta)  # No implicit shared mutation.


@pytest.mark.parametrize("n,limit", [(1, 1), (5, 2), (10, 3), (10, 10), (3, 20), (51, 7), (100, 50)])
def test_no_starvation_duplicates_or_cap_violation_through_full_cycle(n, limit):
    snapshot = universe(n)
    cursor, visited = None, set()
    for _ in range(ceil(n / limit)):
        batch, meta = choose(snapshot, limit, cursor=cursor)
        assert len(batch) == min(n, limit) == len(set(symbols(batch)))
        visited.update(symbols(batch))
        cursor = meta["next_cursor"]
    assert visited == set(symbols(snapshot.instruments))
    assert cursor["completed_cycles"] == 1


def test_wraparound_matches_ring_and_cursor_serializes():
    snapshot = universe(5)
    ordered, full_meta = choose(snapshot, 5)
    initial = full_meta["cursor"]
    cursor = SelectionCursor(**{**initial, "offset": 4})
    batch, meta = choose(snapshot, 3, cursor=cursor)
    assert batch == (ordered[4], ordered[0], ordered[1])
    assert meta["next_cursor"]["offset"] == 2
    assert meta["next_cursor"]["completed_cycles"] == 1
    assert meta["current_batch"]["crosses_boundary"]
    assert choose(snapshot, 3, cursor=asdict(cursor)) == (batch, meta)


def test_empty_pool_has_safe_cursor_and_zero_progress():
    snapshot = universe(0)
    batch, meta = choose(snapshot)
    assert batch == () and meta["selected_count"] == meta["total_eligible_count"] == 0
    assert meta["next_cursor"]["offset"] == 0
    assert choose(snapshot, cursor=meta["next_cursor"])[0] == ()


def test_include_exclude_unknown_and_limit_across_runs():
    snapshot = universe(8)
    controls = ScanControls(max_symbols=2, include_symbols=("S001", "S002", "S003", "S004", "ABSENT"),
                            exclude_symbols=("S002",))
    first, meta = select_universe(snapshot.instruments, controls, universe_version=snapshot.version)
    second, next_meta = select_universe(snapshot.instruments, controls, universe_version=snapshot.version, cursor=meta["next_cursor"])
    assert set(symbols(first + second)) == {"S001", "S003", "S004"}
    assert len(first) == len(second) == 2
    assert meta["total_eligible_count"] == 3 and meta["include_not_found"] == ["ABSENT"]
    assert meta["selection_filtered_count"] == 5 and next_meta["deferred_count"] == 1


def test_membership_change_rebases_after_last_key_instead_of_restarting():
    snapshot = universe(11)
    _, meta = choose(snapshot)
    changed = universe(12)
    batch, result = choose(changed, cursor=meta["next_cursor"])
    assert result["cursor_rebased"] and result["cursor_rebase_reason"] == "SELECTION_POOL_CHANGED"
    assert result["cursor"]["completed_cycles"] == 0
    assert choose(changed, cursor=meta["next_cursor"]) == (batch, result)
    assert meta["next_cursor"]["pool_version"] != result["next_cursor"]["pool_version"]
    seen = set(symbols(batch))
    for _ in range(3):
        batch, result = choose(changed, cursor=result["next_cursor"])
        seen.update(symbols(batch))
    assert seen == set(symbols(changed.instruments))


def test_filter_change_and_empty_to_available_are_audited():
    snapshot = universe()
    batch, meta = choose(snapshot)
    controls = ScanControls(max_symbols=2, exclude_symbols=tuple(symbols(batch)))
    result, changed = select_universe(snapshot.instruments, controls, universe_version=snapshot.version, cursor=meta["next_cursor"])
    assert changed["cursor_rebased"] and not set(symbols(batch)) & set(symbols(result))
    _, empty_meta = choose(universe(0))
    assert choose(snapshot, cursor=empty_meta["next_cursor"])[1]["cursor_rebased"]


@pytest.mark.parametrize("change", [{"offset": -1}, {"offset": True}, {"offset": 1.5},
    {"completed_cycles": -1}, {"selection_version": "future"}, {"last_key": 2}, {"offset": 99}])
def test_bad_cursor_rejected(change):
    snapshot = universe()
    _, meta = choose(snapshot)
    with pytest.raises(ValueError):
        choose(snapshot, cursor={**meta["next_cursor"], **change})


def test_custom_strategy_cannot_escape_pool_cap_or_duplicate():
    snapshot = universe()
    class Invalid:
        def select(self, instruments, context, limit):
            return (instruments[0], instruments[0]), {}
    with pytest.raises(ValueError, match="violated"):
        choose(snapshot, strategy=Invalid())


def test_unknown_strategy_and_alphabetical_cursor_fail_explicitly():
    snapshot = universe()
    with pytest.raises(ValueError):
        choose(snapshot, strategy="LIQUIDITY_AWARE")
    _, meta = choose(snapshot)
    with pytest.raises(ValueError):
        choose(snapshot, strategy="ALPHABETICAL", cursor=meta["next_cursor"])
