"""Broad-universe verified daily capture: universe, frozen plans, batches, resume, retries, failures,
deadline, coverage, status, missing export, scheduler and policy guards. Providers are fakes only."""
from datetime import timedelta
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

import pytest

from app.backtesting.models import digest, utc
from app.data.universe import AngelUniverseProvider, UniverseService
from app.data.universe.models import UniverseInstrument, UniverseSnapshot
from app.historical_data import ArchiveStore, RecordType
from app.historical_data import broad_capture_plan as bp
from app.historical_data import broad_capture_runner as br
from app.historical_data import broad_capture_schedule as bsched
from app.historical_data import broad_capture_status as bs
from app.historical_data import capture_runner, capture_schedule, capture_status
from app.historical_data import daily_bar_capture as capture_module
from app.historical_data.capture_lock import owner_state
from app.historical_data.daily_bar_capture import CaptureReason as R, CaptureUnavailable
from test_capture_operations import PWSH, WINDOWS_REPO, finish, holder
from test_daily_bar_capture import AFTER_CLOSE, SESSION, Clock, FakeProvider, row, write_calendar

ROOT = Path(__file__).resolve().parents[1]
MASTER_BASELINE = "3fa9da4"
CLOCK_FIX_BASELINE = "7207476"
CLOCK_FIX_COMMIT = "9572ba7bda64413a4e1faa0064eda85c3763c255"
SECRET = "SECRET-TOKEN-b20d"
NEXT_OPEN = "2026-10-06T09:15:00+05:30"
LATER = "2026-10-05T19:00:00+05:30"
BROAD_MODULES = ("broad_capture_plan.py", "broad_capture_runner.py", "broad_capture_status.py",
                 "broad_capture_schedule.py")


@pytest.fixture(autouse=True)
def calendar_dir(tmp_path, monkeypatch):
    directory = tmp_path / "calendars"
    monkeypatch.setattr("app.data.calendar_cache.CACHE_DIR", directory)
    write_calendar(directory)
    return directory


@pytest.fixture
def root(tmp_path):
    return tmp_path / "archive root"


def names(n, prefix="S"):
    return [f"{prefix}{i:04d}" for i in range(n)]


def master_row(symbol, token, **changes):
    return {"symbol": symbol + "-EQ", "name": symbol, "token": str(token), "exch_seg": "NSE",
            "instrumenttype": "", "expiry": "", "lotsize": "1", "tick_size": "5", **changes}


class Master:
    def __init__(self, rows, at):
        self.rows, self.at = rows, at

    def snapshot(self):
        if isinstance(self.rows, Exception):
            raise self.rows
        return self.rows, self.at


class ClockedMaster:
    """Like AngelInstrumentMaster: the snapshot is stamped with the clock read when retrieval completes."""

    def __init__(self, rows, clock, *, age=timedelta(0), download=None, skew=timedelta(0)):
        self.rows, self.clock, self.age, self.download, self.skew = rows, clock, age, download, skew
        self.snapshots = 0

    def snapshot(self):
        self.snapshots += 1
        if isinstance(self.rows, Exception):
            raise self.rows
        if self.download:
            self.download()
        return self.rows, utc(self.clock()) - self.age + self.skew


def slow_download(clock, seconds):
    def download():
        clock.t += timedelta(seconds=seconds)
    return download


class Sources:
    """Injected universe + provider (production uses the Angel instrument master and AngelOneProvider)."""

    def __init__(self, symbols=(), *, provider=None, extra_rows=(), age=timedelta(minutes=1), download=None):
        self.rows = [master_row(s, 1000 + i) for i, s in enumerate(symbols)] + list(extra_rows)
        self.provider = provider or FakeProvider("ANGEL_ONE")
        self.age, self.download, self.universe_calls, self.adapter_requests = age, download, 0, []

    def universe(self, clock):
        self.universe_calls += 1
        master = ClockedMaster(self.rows, clock, age=self.age, download=self.download)
        return UniverseService(AngelUniverseProvider(master), clock=clock).load(mode="LIVE")

    def adapter(self, name, benchmarks):
        self.adapter_requests.append((name, tuple(sorted(benchmarks))))
        return self.provider


class Sleeps(list):
    def __init__(self, action=None):
        super().__init__()
        self.action = action

    def __call__(self, seconds):
        self.append(seconds)
        if self.action:
            self.action(len(self), seconds)


class Crash(BaseException):
    """Simulates the process being killed mid-batch (not an Exception, so nothing swallows it)."""


class Flaky(FakeProvider):
    def __init__(self, failures, **options):
        super().__init__("ANGEL_ONE", **options)
        self.failures = dict(failures)

    def fetch(self, symbol, exchange, session, clock):
        if self.failures.get(symbol, 0) > 0:
            self.failures[symbol] -= 1
            self.calls.append(symbol)
            raise CaptureUnavailable(R.PROVIDER_UNAVAILABLE)
        return super().fetch(symbol, exchange, session, clock)


def broad(capsys, root, sources, *extra, start=AFTER_CLOSE, clock=None, sleep=None, fast=True):
    args = ["--provider", "ANGEL_ONE", "--archive-root", str(root)]
    if fast:
        args += ["--sleep-between-symbols", "0", "--sleep-between-batches", "0", "--retry-backoff-seconds", "0"]
    code = br.main(args + list(extra), sources=sources, clock=clock or Clock(start), sleep=sleep if sleep is not None else Sleeps())
    return code, json.loads(capsys.readouterr().out)


def verified(root, symbol):
    store = ArchiveStore(root)
    if symbol not in store.keys(RecordType.BAR):
        return []
    return [r for r in store.read(RecordType.BAR, symbol) if bp.is_forward_capture(r)]


def bar_total(root):
    store = ArchiveStore(root)
    return sum(len(store.read(RecordType.BAR, k)) for k in store.keys(RecordType.BAR))


def records_bytes(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in (root / "records").rglob("*") if p.is_file()}


def tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def session_store(root, session=SESSION):
    return bp.SessionPlanStore(root, "NSE", session)


def status(root, now=LATER, **options):
    return bs.broad_capture_status(root, now=utc(now), **options)


def universe_of(symbols, now=AFTER_CLOSE, reverse_rows=False):
    sources = Sources(symbols)
    if reverse_rows:
        sources.rows.reverse()
    return bp.capture_universe(sources.universe(Clock(now)))


def make_plan(symbols, batch_size=25, limit=None, benchmarks=("^NSEI",), created=AFTER_CLOSE):
    request = bp.plan_request(exchange="NSE", session_date=SESSION, provider="ANGEL_ONE", benchmarks=benchmarks,
                              batch_size=batch_size, limit=limit, settlement_minutes=60)
    return bp.build_plan(request, universe_of(symbols), session_close=utc("2026-10-05T15:30:00+05:30"),
                         capture_window_closes_at=utc(NEXT_OPEN), created_at=utc(created))


# ---- universe selection reuses production eligibility ----------------------------------------------------------

def test_universe_reuses_production_eligibility_and_counts_exclusions():
    extra = [master_row("FUTX", 1, exch_seg="NFO", instrumenttype="FUTSTK"), master_row("OPTX", 2, instrumenttype="OPTSTK"),
             master_row("DERIV", 3, expiry="30OCT2026"), master_row("NIFTYBEES", 4), master_row("ABCETF", 5, instrumenttype="ETF"),
             {**master_row("BEX", 6), "symbol": "BEX-BE"}, {**master_row("IDX", 7), "symbol": "Nifty 50", "instrumenttype": "AMXIDX"},
             master_row("DUP", 8), master_row("DUP", 9)]
    universe = bp.capture_universe(Sources(["AAA", "ZZZ"], extra_rows=extra).universe(Clock(AFTER_CLOSE)))
    assert universe.symbols == ("AAA", "ZZZ")
    assert universe.labels == ("CURRENT_OPERATIONAL_CAPTURE_UNIVERSE", "NOT_SURVIVORSHIP_FREE_EVIDENCE")
    assert universe.source == "ANGEL_INSTRUMENT_MASTER" and sum(universe.excluded.values()) == len(extra)
    assert {"NON_NSE", "NON_EQUITY_TYPE", "DERIVATIVE_EXPIRY", "ETF_NAMING_EXCLUSION", "ETF_OR_FUND_EXCLUDED",
            "NON_EQ_SERIES", "CONFLICTING_INSTRUMENT_IDENTITY"} <= set(universe.excluded)


def test_nse_documented_dummy_suffix_is_excluded_deterministically_from_plans():
    test_symbols = ("011NSETEST", "021NSETEST", "031NSETEST", "041NSETEST", "051NSETEST")
    real_symbols = ("INFY", "RELIANCE", "TCS")
    rows = [master_row(symbol, 2000 + i) for i, symbol in enumerate(real_symbols)]
    rows += [master_row(symbol, 3000 + i) for i, symbol in enumerate(test_symbols)]
    request = bp.plan_request(exchange="NSE", session_date=SESSION, provider="ANGEL_ONE", benchmarks=("^NSEI",),
                              batch_size=2, limit=None, settlement_minutes=60)

    plans = []
    for ordered_rows in (rows, list(reversed(rows))):
        snapshot = Sources(extra_rows=ordered_rows).universe(Clock(AFTER_CLOSE))
        universe = bp.capture_universe(snapshot)
        plan = bp.build_plan(request, universe, session_close=utc("2026-10-05T15:30:00+05:30"),
                             capture_window_closes_at=utc(NEXT_OPEN), created_at=utc(AFTER_CLOSE))
        assert universe.symbols == tuple(sorted(real_symbols))
        assert universe.excluded["TEST_INSTRUMENT"] == len(test_symbols)
        assert all(symbol not in plan.symbols for symbol in test_symbols)
        assert all(symbol not in batch for batch in plan.batches for symbol in test_symbols)
        assert plan.eligible_count == len(real_symbols)
        plans.append(plan)

    assert plans[0].universe_hash == plans[1].universe_hash
    assert plans[0].symbols_hash == plans[1].symbols_hash
    assert plans[0].plan_hash == plans[1].plan_hash


def test_capture_eligibility_never_guesses_unkeyable_or_ambiguous_instruments():
    now = utc(AFTER_CLOSE)

    def item(symbol, **changes):
        values = dict(symbol=symbol, exchange="NSE", trading_symbol=symbol + "-EQ", instrument_type=None, series="EQ",
                      provider="ANGEL_INSTRUMENT_MASTER", observed_at=now, available_at=now, token="1")
        values.update(changes)
        return UniverseInstrument(**values)
    snapshot = UniverseSnapshot((item("GOOD", token="9"), item("TWIN"), item("^IDX"), item("NOTOKEN", token=None),
                                 item("BSEX", exchange="BSE"), item("TWIN", token="2")),
                                "ANGEL_INSTRUMENT_MASTER", "v", now, now)
    universe = bp.capture_universe(snapshot)
    assert universe.symbols == ("GOOD",)
    assert universe.excluded == {"CAPTURE_AMBIGUOUS_SYMBOL": 2, "CAPTURE_NOT_NSE_CASH_EQUITY": 2,
                                 "CAPTURE_SYMBOL_PATTERN_UNSUPPORTED": 1}


def shared_token_snapshot(order):
    now = utc(AFTER_CLOSE)
    tokens = {"AAA": "7", "BBB": "7", "CCC": "8", "DDD": "9", "EEE": "10", "FFF": "10", "GGG": "10"}
    items = [UniverseInstrument(symbol=s, exchange="NSE", trading_symbol=s + "-EQ", instrument_type=None, series="EQ",
                                provider="ANGEL_INSTRUMENT_MASTER", observed_at=now, available_at=now,
                                token=tokens[s]) for s in order]
    return UniverseSnapshot(tuple(items), "ANGEL_INSTRUMENT_MASTER", "v", now, now)


def test_symbols_sharing_a_token_are_all_excluded_independent_of_order():
    order = ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG"]
    universes = [bp.capture_universe(shared_token_snapshot(o))
                 for o in (order, list(reversed(order)), ["BBB", "GGG", "CCC", "AAA", "FFF", "DDD", "EEE"])]
    for universe in universes:
        assert universe.symbols == ("CCC", "DDD")
        assert universe.excluded == {"CAPTURE_AMBIGUOUS_TOKEN": 5}
    assert len({(u.instruments, tuple(u.excluded.items())) for u in universes}) == 1
    unique_only = bp.capture_universe(shared_token_snapshot(["DDD", "CCC"]))
    assert unique_only.instruments == universes[0].instruments == (("CCC", "CCC-EQ", "8"), ("DDD", "DDD-EQ", "9"))
    assert unique_only.excluded == {}


def test_shared_token_never_reaches_plan_manifest_or_provider(root, capsys):
    sources = Sources(names(6))
    sources.rows.append(master_row("TWIN", 1000))  # same Angel token as S0000
    code, out = broad(capsys, root, sources, "--batch-size", "2")
    assert code == 0 and out["plan"]["universe_size"] == 5 and out["plan"]["excluded_counts"]["CAPTURE_AMBIGUOUS_TOKEN"] == 2
    plan_files = [v for k, v in tree(root).items() if "/plans/" in k]
    assert len(plan_files) == 1 and b"TWIN" not in plan_files[0] and b'"S0000"' not in plan_files[0]
    assert b'"CAPTURE_AMBIGUOUS_TOKEN":2' in plan_files[0].replace(b" ", b"")
    assert "TWIN" not in sources.provider.calls and "S0000" not in sources.provider.calls
    assert not verified(root, "TWIN") and not verified(root, "S0000") and verified(root, "S0001")


def test_historical_replay_universe_is_refused_for_capture():
    snapshot = UniverseService(AngelUniverseProvider(Master([master_row("AAA", 1)], utc(AFTER_CLOSE)))).load(
        mode="HISTORICAL_REPLAY", evaluation_time=utc(AFTER_CLOSE))
    with pytest.raises(bp.UniverseUnavailable):
        bp.capture_universe(snapshot)


# ---- universe freshness clock ordering (hotfix: freshness judged after the master download) --------------------

class FakeAdapterSources(br.ProductionSources):
    """The production universe path with a stand-in master; the provider is a fake (no Angel calls)."""

    def __init__(self, master, provider=None):
        super().__init__()
        self._master = master
        self.provider = provider or FakeProvider("ANGEL_ONE")

    def adapter(self, provider, benchmarks):
        return self.provider


def production_universe(seconds=0, *, age=timedelta(0), skew=timedelta(0), start=AFTER_CLOSE):
    clock = Clock(start)
    master = ClockedMaster([master_row(s, 1000 + i) for i, s in enumerate(names(3))], clock, age=age, skew=skew,
                           download=slow_download(clock, seconds))
    return FakeAdapterSources(master).universe(clock), clock


def universe_failure(snapshot):
    return [w for w in snapshot.warnings if w.startswith("UNIVERSE_PROVIDER_FAILURE")]


@pytest.mark.parametrize("seconds", [0, 1, 90, 600])
def test_production_universe_fetched_after_load_started_is_fresh_not_future(seconds):
    snapshot, clock = production_universe(seconds)
    assert snapshot.status == "AVAILABLE" and not universe_failure(snapshot)
    assert snapshot.point_in_time_status == "CURRENT_ONLY_NOT_SURVIVORSHIP_FREE"
    assert snapshot.observed_at <= snapshot.available_at <= clock.t
    assert utc(snapshot.available_at) >= utc(AFTER_CLOSE) + timedelta(seconds=seconds)
    assert bp.capture_universe(snapshot).symbols == tuple(names(3))


def test_strict_guard_still_rejects_snapshot_newer_than_the_evaluation_time():
    clock = Clock(AFTER_CLOSE)
    entered = clock()
    master = ClockedMaster([master_row("AAA", 1)], clock, download=slow_download(clock, 90))
    old_caller = UniverseService(AngelUniverseProvider(master)).load(mode="LIVE", evaluation_time=entered)
    assert universe_failure(old_caller) == ["UNIVERSE_PROVIDER_FAILURE: STALE_OR_FUTURE_UNIVERSE_SNAPSHOT"]
    future, _ = production_universe(90, skew=timedelta(minutes=5))
    assert future.status == "UNAVAILABLE" and future.instruments == ()
    assert universe_failure(future) == ["UNIVERSE_PROVIDER_FAILURE: STALE_OR_FUTURE_UNIVERSE_SNAPSHOT"]
    with pytest.raises(bp.UniverseUnavailable):
        bp.capture_universe(future)


@pytest.mark.parametrize("age,ok", [(timedelta(hours=11, minutes=59), True), (timedelta(hours=12, minutes=1), False),
                                    (timedelta(hours=13), False)])
def test_max_age_is_unchanged_for_post_fetch_evaluation(age, ok):
    snapshot, _ = production_universe(30, age=age)
    assert (snapshot.status == "AVAILABLE") is ok
    if not ok:
        assert universe_failure(snapshot) == ["UNIVERSE_PROVIDER_FAILURE: STALE_OR_FUTURE_UNIVERSE_SNAPSHOT"]


@pytest.mark.parametrize("seconds", [0, 600])
def test_plan_only_on_slow_cache_miss_succeeds_and_writes_nothing(root, capsys, seconds):
    clock = Clock(AFTER_CLOSE)
    master = ClockedMaster([master_row(s, 1000 + i) for i, s in enumerate(names(7))], clock,
                           download=slow_download(clock, seconds))
    sources = FakeAdapterSources(master)
    code, out = broad(capsys, root, sources, "--batch-size", "3", "--benchmarks", "^NSEI", "--plan-only", clock=clock)
    assert code == 0 and out["outcome"] == "PLAN_ONLY" and out["writes"] == "NONE" and out["capturable_now"] is True
    assert out["plan"]["symbol_count"] == 7 and out["plan"]["batch_count"] == 3 and out["would"] == "CREATE"
    assert "UNIVERSE_UNAVAILABLE" not in json.dumps(out) and master.snapshots == 1
    assert out["plan"]["universe_labels"] == ["CURRENT_OPERATIONAL_CAPTURE_UNIVERSE", "NOT_SURVIVORSHIP_FREE_EVIDENCE"]
    assert out["plan"]["created_at"] >= utc(AFTER_CLOSE).isoformat()
    assert not root.exists() and not sources.provider.calls


def test_full_run_with_slow_master_download_captures_through_production_universe(root, capsys):
    clock = Clock(AFTER_CLOSE)
    master = ClockedMaster([master_row(s, 1000 + i) for i, s in enumerate(names(5))], clock,
                           download=slow_download(clock, 300))
    sources = FakeAdapterSources(master)
    code, out = broad(capsys, root, sources, "--batch-size", "2", clock=clock)
    assert code == 0 and out["outcome"] == "COMPLETED", out
    assert all(verified(root, s) for s in names(5)) and master.snapshots == 1


def test_production_universe_never_queries_master_for_historical_replay():
    master = ClockedMaster([master_row("AAA", 1)], Clock(AFTER_CLOSE))
    snapshot = UniverseService(AngelUniverseProvider(master)).load(mode="HISTORICAL_REPLAY",
                                                                  evaluation_time=utc(AFTER_CLOSE))
    assert snapshot.point_in_time_status == "HISTORICAL_UNIVERSE_UNAVAILABLE" and master.snapshots == 0


def test_clock_hotfix_touches_only_broad_runner_and_its_tests():
    paths = ["app", "scripts", "real_market_scan.py"]
    # Audit the frozen hotfix, rather than every later milestone on this branch.
    changed = subprocess.check_output(["git", "diff", "--name-only", CLOCK_FIX_BASELINE, CLOCK_FIX_COMMIT, "--", *paths],
                                      cwd=ROOT).decode().split()
    assert set(changed) <= {"app/historical_data/broad_capture_runner.py"}, changed


@pytest.mark.parametrize("sources", [Sources(), Sources(["AAA"], age=timedelta(hours=13))])
def test_unavailable_or_stale_universe_blocks_without_plan(root, capsys, sources):
    if not sources.rows:
        sources.rows = RuntimeError(SECRET)
    code, out = broad(capsys, root, sources)
    assert code == 2 and out["systemic_reasons"] == [br.UNIVERSE_UNAVAILABLE]
    assert not (root / "capture_plans").exists() and not sources.provider.calls and SECRET not in json.dumps(out)


# ---- plan identity, determinism, batching ----------------------------------------------------------------------

def test_plan_is_deterministic_sha256_and_independent_of_input_order_and_creation_time():
    symbols = names(120)
    first = make_plan(symbols)
    shuffled = bp.build_plan(bp.plan_request(exchange="nse", session_date=SESSION, provider="angel_one",
                                             benchmarks=["^nsei", "^NSEI"], batch_size=25, limit=None, settlement_minutes=60),
                             universe_of(symbols, reverse_rows=True), session_close=utc("2026-10-05T15:30:00+05:30"),
                             capture_window_closes_at=utc(NEXT_OPEN), created_at=utc(LATER))
    assert first.plan_hash == shuffled.plan_hash and first.symbols == tuple(sorted(symbols))
    assert first.created_at != shuffled.created_at
    assert re.fullmatch(r"[0-9a-f]{64}", first.plan_hash) and first.plan_hash == digest(first.identity())
    assert first.universe_labels == bp.UNIVERSE_LABELS and first.benchmarks == ("^NSEI",)
    assert first.capture_policy_version == bp.CAPTURE_POLICY_VERSION and first.exchange == "NSE"


@pytest.mark.parametrize("change", [{"batch_size": 30}, {"limit": 10}, {"benchmarks": ()},
                                    {"symbols": names(121)}])
def test_any_identity_input_changes_plan_hash(change):
    base = dict(symbols=names(120), batch_size=25, limit=None, benchmarks=("^NSEI",))
    assert make_plan(**base).plan_hash != make_plan(**{**base, **change}).plan_hash


@pytest.mark.parametrize("count,size", [(1, 1), (120, 25), (100, 25), (7, 50), (501, 500), (2000, 50)])
def test_batches_are_fixed_size_ordered_without_overlap_or_omission(count, size):
    symbols = tuple(names(count))
    batches = bp.split_batches(symbols, size)
    assert tuple(s for b in batches for s in b) == symbols
    assert all(len(b) == size for b in batches[:-1]) and 1 <= len(batches[-1]) <= size
    assert len(batches) == -(-count // size)


@pytest.mark.parametrize("bad", [0, -1, 501, True, 2.5])
def test_invalid_batch_size_rejected(bad):
    with pytest.raises(ValueError):
        bp.split_batches(("A",), bad)


def test_benchmarks_stay_separate_from_stock_universe():
    plan = make_plan(names(5))
    assert "^NSEI" not in plan.symbols and plan.benchmarks == ("^NSEI",)
    with pytest.raises(ValueError):
        bp.plan_request(exchange="NSE", session_date=SESSION, provider="ANGEL_ONE", benchmarks=["NIFTY"],
                        batch_size=5, limit=None, settlement_minutes=60)


def test_tampered_plan_with_recomputed_checksum_is_rejected():
    plan = make_plan(names(10), batch_size=3).to_dict()
    plan["batches"][0] = plan["batches"][0][:-1]
    with pytest.raises(bp.PlanCorruptionError):
        bp.BroadCapturePlan.from_dict(plan)


# ---- configuration guards ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("extra,detail", [(["--provider", "YAHOO"], "ANGEL_ONE"), (["--exchange", "BSE"], "NSE"),
                                          (["--benchmarks", "NIFTY"], "index")])
def test_invalid_config_blocks_before_lock_universe_or_provider(root, capsys, extra, detail):
    sources = Sources(names(3))
    code, out = broad(capsys, root, sources, *extra)
    assert code == 2 and out["outcome"] == "CONFIG_INVALID" and detail in out["detail"]
    assert not root.exists() and sources.universe_calls == 0 and not sources.provider.calls


@pytest.mark.parametrize("extra", [["--batch-size", "0"], ["--batch-size", "501"], ["--max-attempts", "6"],
                                   ["--max-attempts", "0"], ["--sleep-between-symbols", "-1"],
                                   ["--sleep-between-symbols", "nan"], ["--sleep-between-batches", "61"],
                                   ["--retry-backoff-seconds", "inf"], ["--limit", "0"], ["--max-batches", "0"]])
def test_unbounded_or_invalid_operational_limits_rejected(root, extra):
    with pytest.raises(SystemExit):
        br.main(["--provider", "ANGEL_ONE", "--archive-root", str(root), *extra], sources=Sources(["AAA"]))
    assert not root.exists()


def test_yahoo_is_not_a_production_broad_provider():
    assert bp.BROAD_CAPTURE_PROVIDERS == {"ANGEL_ONE"}
    with pytest.raises(br.ConfigError):
        br.ProductionSources().adapter("YAHOO", {"^NSEI"})


# ---- end-to-end capture, frozen plan, resume ---------------------------------------------------------------------

def test_full_capture_archives_universe_and_benchmark_through_existing_archive(root, capsys):
    sources = Sources(names(7))
    code, out = broad(capsys, root, sources, "--batch-size", "3")
    assert code == 0 and out["outcome"] == "COMPLETED" and out["plan"]["plan_kind"] == bp.FULL_PLAN
    cov = out["coverage"]
    assert (cov["requested_symbols"], cov["verified_archived"], cov["coverage_percent"]) == (7, 7, 100.0)
    assert cov["benchmarks"] == {"^NSEI": "CAPTURED"} and cov["complete"] and cov["broad_universe_complete"]
    assert (cov["completed_batches"], cov["total_batches"]) == (3, 3)
    assert sources.provider.calls == ["^NSEI", *names(7)]
    for symbol in names(7) + ["^NSEI"]:
        [record] = verified(root, symbol)
        assert record.source == "ANGEL_ONE" and record.event_date() == SESSION
    assert sources.adapter_requests == [("ANGEL_ONE", ("^NSEI",))]
    ArchiveStore(root).verify()
    assert {p.name for p in root.iterdir()} <= {"records", "manifests.jsonl", "quarantine", "capture_plans", "locks"}
    assert not (root / "capture_runs").exists()


def test_interrupted_run_resumes_from_archive_truth_with_same_plan(root, capsys):
    symbols = names(120)
    first = FakeProvider("ANGEL_ONE", data={s: [] for s in symbols[60:75]}, errors={symbols[75]: Crash()})
    sources = Sources(symbols, provider=first)
    with pytest.raises(Crash):
        br.main(["--provider", "ANGEL_ONE", "--archive-root", str(root), "--batch-size", "25",
                 "--sleep-between-symbols", "0", "--sleep-between-batches", "0"],
                sources=sources, clock=Clock(AFTER_CLOSE), sleep=Sleeps())
    capsys.readouterr()
    assert owner_state(root)["state"] == "FREE"
    assert [s for s in symbols if verified(root, s)] == symbols[:60]
    [plan_hash] = [p.stem for p in (session_store(root).directory / "plans").iterdir()]
    checkpoint = session_store(root).load_checkpoint(plan_hash)
    assert checkpoint["invocations"][-1]["outcome"] == "IN_PROGRESS"
    middle = status(root, now="2026-10-05T18:00:00+05:30")
    assert middle["status"] == "PARTIAL" and middle["latest_session"]["captured_count"] == 60
    assert middle["latest_session"]["completed_batches"] == 2 and middle["latest_session"]["total_batches"] == 5

    completed_batches = {k: v for k, v in records_bytes(root).items() if any(s in k for s in symbols[:50])}
    sources.provider = second = FakeProvider("ANGEL_ONE")
    sources.rows.append(master_row("NEWLISTING", 99))  # master changed mid-session: plan stays frozen
    code, out = broad(capsys, root, sources, "--batch-size", "25", start="2026-10-05T18:30:00+05:30")
    assert code == 0 and out["outcome"] == "COMPLETED" and out["plan"]["plan_hash"] == plan_hash
    assert out["plan_selection"] == {"action": "RESUMED_FROZEN_PLAN", "universe_recomputed": False}
    assert sources.universe_calls == 1 and second.calls == symbols[60:]
    assert out["already_archived_skipped"] == 60 and len(out["interrupted_invocations_detected"]) == 1
    assert out["coverage"]["coverage_percent"] == 100.0 and out["coverage"]["completed_batches"] == 5
    assert all(len(verified(root, s)) == 1 for s in symbols + ["^NSEI"]) and bar_total(root) == 121
    assert not verified(root, "NEWLISTING")
    assert all(records_bytes(root)[k] == v for k, v in completed_batches.items()) and len(completed_batches) == 50
    outcomes = [i["outcome"] for i in session_store(root).load_checkpoint(plan_hash)["invocations"]]
    assert outcomes == ["INTERRUPTED", "COMPLETED"]

    before = records_bytes(root)
    sources.provider = third = FakeProvider("ANGEL_ONE")
    code, out = broad(capsys, root, sources, "--batch-size", "25", start="2026-10-05T19:30:00+05:30")
    assert code == 0 and not third.calls and records_bytes(root) == before and out["capture_runs"] == 0


def test_universe_change_takes_effect_only_for_a_later_session(root, capsys):
    sources = Sources(names(4))
    assert broad(capsys, root, sources)[0] == 0
    sources.rows = sources.rows[1:] + [master_row("FRESH", 77)]
    code, out = broad(capsys, root, sources, start="2026-10-05T20:00:00+05:30")
    assert code == 0 and out["plan_selection"]["universe_recomputed"] is False and sources.universe_calls == 1
    code, out = broad(capsys, root, sources, start="2026-10-06T17:00:00+05:30")
    assert code == 0 and out["session_date"] == "2026-10-06" and sources.universe_calls == 2
    assert "FRESH" in out["plan"]["first_symbols"] and verified(root, "FRESH")
    assert len(verified(root, "S0000")) == 1


def test_settings_change_creates_explicit_revision_and_never_recaptures(root, capsys):
    sources = Sources(names(6))
    code, first = broad(capsys, root, sources, "--batch-size", "2", "--max-batches", "1")
    assert code == 1 and first["stop_reason"] == "MAX_BATCHES_REACHED"
    assert first["coverage"]["verified_archived"] == 2 and first["coverage"]["not_attempted"] == 4
    sources.provider = second = FakeProvider("ANGEL_ONE")
    code, out = broad(capsys, root, sources, "--batch-size", "3", start="2026-10-05T18:00:00+05:30")
    assert code == 0 and out["plan_selection"]["action"] == "NEW_REVISION"
    assert out["plan_selection"]["superseded_plan_hash"] == first["plan"]["plan_hash"]
    assert out["plan"]["plan_hash"] != first["plan"]["plan_hash"] and second.calls == names(6)[2:]
    activations = session_store(root).activations()
    assert [a["revision"] for a in activations] == [1, 2] and activations[1]["reason"] == "SETTINGS_CHANGED"
    assert session_store(root).load_plan(first["plan"]["plan_hash"]).batch_size == 2
    assert status(root)["latest_session"]["plan"]["revision"] == 2


def test_max_batches_stops_cleanly_and_next_run_continues(root, capsys):
    sources = Sources(names(10))
    code, out = broad(capsys, root, sources, "--batch-size", "3", "--max-batches", "2")
    assert code == 1 and out["batches_attempted"] == ["BENCHMARKS", 0, 1]
    code, out = broad(capsys, root, sources, "--batch-size", "3", "--max-batches", "2",
                      start="2026-10-05T18:00:00+05:30")
    assert code == 0 and out["batches_attempted"] == [2, 3] and out["coverage"]["complete"]


def test_limit_produces_explicit_limited_plan_never_full_coverage(root, capsys):
    sources = Sources(names(6))
    code, out = broad(capsys, root, sources, "--limit", "3")
    assert code == 0 and out["outcome"] == "LIMITED_PLAN_COMPLETED"
    assert out["plan"]["plan_kind"] == bp.LIMITED_PLAN and out["plan"]["symbol_count"] == 3
    assert out["coverage"]["universe_size"] == 6 and not out["coverage"]["broad_universe_complete"]
    report = status(root)
    assert report["status"] == "PARTIAL" and report["latest_session"]["state"] == "LIMITED_COMPLETE"
    assert "LIMITED_TEST_PLAN_IS_NOT_BROAD_UNIVERSE_COVERAGE" in report["partial_reasons"]
    code, out = broad(capsys, root, sources, start="2026-10-05T18:00:00+05:30")
    assert code == 0 and out["plan_selection"]["action"] == "NEW_REVISION" and out["outcome"] == "COMPLETED"


def test_existing_fixed_list_capture_and_broad_capture_share_one_archive(root, capsys, monkeypatch):
    monkeypatch.setattr(capture_module, "utc_now", Clock(AFTER_CLOSE))
    monkeypatch.setattr(capture_runner, "adapter", lambda name, benchmarks: FakeProvider(name))
    assert capture_runner.main(["--symbols", "S0001", "--provider", "ANGEL_ONE", "--archive-root", str(root)]) == 0
    capsys.readouterr()
    sources = Sources(names(3))
    code, out = broad(capsys, root, sources, start="2026-10-05T18:00:00+05:30")
    assert code == 0 and sources.provider.calls == ["^NSEI", "S0000", "S0002"]
    monkeypatch.setattr(capture_module, "utc_now", Clock("2026-10-05T18:30:00+05:30"))
    assert capture_runner.main(["--symbols", "S0001,S0002", "--provider", "ANGEL_ONE",
                                "--archive-root", str(root)]) == 0
    fixed = json.loads(capsys.readouterr().out)
    assert fixed["counts"]["DUPLICATE"] == 2 and fixed["counts"]["ARCHIVED"] == 0
    assert all(len(verified(root, s)) == 1 for s in names(3))
    assert capture_status.capture_status(root, ["S0001"], now=utc(LATER))["status"] in {"HEALTHY", "PARTIAL"}


# ---- failure classes, retries, pacing ----------------------------------------------------------------------------

def test_symbol_local_failures_do_not_stop_the_universe(root, capsys):
    provider = FakeProvider("ANGEL_ONE", errors={"S0001": CaptureUnavailable(R.INSTRUMENT_UNMAPPED)},
                            data={"S0002": [row(SESSION, open=None)], "S0003": []})
    code, out = broad(capsys, root, Sources(names(6), provider=provider), "--batch-size", "2")
    cov = out["coverage"]
    assert code == 1 and out["outcome"] == "PARTIAL" and out["batches_attempted"] == ["BENCHMARKS", 0, 1, 2]
    assert (cov["verified_archived"], cov["unavailable"], cov["rejected"], cov["not_attempted"]) == (3, 2, 1, 0)
    assert cov["missing_reasons"] == {R.INSTRUMENT_UNMAPPED: 1, R.INCOMPLETE_OHLC: 1, R.NO_SESSION_ROW: 1}
    assert out["missing_sample"] == ["S0001", "S0002", "S0003"] and provider.calls.count("S0001") == 1


def test_transient_failure_retried_with_bounded_backoff_then_archived(root, capsys):
    provider = Flaky({"S0001": 2})
    sleeps = Sleeps()
    code, out = broad(capsys, root, Sources(names(3), provider=provider), "--benchmarks", "",
                      "--sleep-between-symbols", "0", "--sleep-between-batches", "0", "--retry-backoff-seconds", "1.5",
                      sleep=sleeps, fast=False)
    assert code == 0 and provider.calls.count("S0001") == 3 and sleeps == [1.5, 3.0]
    assert provider.calls.count("S0000") == 1 and verified(root, "S0001")


def test_persistent_transient_failure_stops_after_max_attempts_and_continues(root, capsys):
    provider = Flaky({"S0001": 99})
    code, out = broad(capsys, root, Sources(names(4), provider=provider), "--benchmarks", "", "--batch-size", "2",
                      "--max-attempts", "3")
    assert code == 1 and provider.calls.count("S0001") == 3
    assert out["coverage"]["missing_reasons"] == {R.PROVIDER_UNAVAILABLE: 1} and verified(root, "S0003")


def test_backoff_is_capped(root, capsys):
    sleeps = Sleeps()
    broad(capsys, root, Sources(names(1), provider=Flaky({"S0000": 99})), "--benchmarks", "", "--max-attempts", "5",
          "--sleep-between-symbols", "0", "--retry-backoff-seconds", "60", sleep=sleeps, fast=False)
    assert sleeps == [60.0, 60.0, 60.0, 60.0] and max(sleeps) <= br.MAX_PAUSE_SECONDS


def test_provider_wide_outage_stops_all_further_batches(root, capsys):
    provider = Flaky({s: 99 for s in names(6)})
    code, out = broad(capsys, root, Sources(names(6), provider=provider), "--benchmarks", "", "--batch-size", "2")
    assert code == 2 and out["systemic_reasons"] == [R.PROVIDER_WIDE_FAILURE] and out["stop_reason"] == "SYSTEMIC_FAILURE"
    assert provider.calls == ["S0000", "S0001"] * 3 and out["coverage"]["not_attempted"] == 4
    assert status(root, now="2026-10-05T19:00:00+05:30")["status"] == "BLOCKED"


def test_authentication_failure_is_systemic_and_never_retried(root, capsys):
    provider = FakeProvider("ANGEL_ONE", auth=R.PROVIDER_AUTH_UNAVAILABLE)
    sleeps = Sleeps()
    code, out = broad(capsys, root, Sources(names(6), provider=provider), "--batch-size", "2", sleep=sleeps)
    assert code == 2 and out["systemic_reasons"] == [R.PROVIDER_AUTH_UNAVAILABLE] and not provider.calls
    assert out["batches_attempted"] == ["BENCHMARKS"] and sleeps == [] and bar_total(root) == 0
    report = status(root)
    assert report["status"] == "BLOCKED" and report["latest_session"]["systemic_failures"] == [R.PROVIDER_AUTH_UNAVAILABLE]


def test_pacing_is_serial_and_bounded(root, capsys):
    sleeps = Sleeps()
    provider = FakeProvider("ANGEL_ONE")
    code, _ = broad(capsys, root, Sources(names(5), provider=provider), "--benchmarks", "", "--batch-size", "2",
                    "--sleep-between-symbols", "0.5", "--sleep-between-batches", "3", sleep=sleeps, fast=False)
    assert code == 0 and provider.calls == names(5) and sleeps == [0.5, 3.0, 0.5, 0.5, 3.0, 0.5]


def test_default_limits_are_conservative():
    args = br.build_parser().parse_args(["--provider", "ANGEL_ONE"])
    assert args.batch_size == 50 and args.max_attempts == 3 and args.sleep_between_symbols > 0
    assert args.sleep_between_batches > 0 and args.benchmarks == "^NSEI" and args.limit is None


# ---- capture window / deadline -----------------------------------------------------------------------------------

def test_window_expiry_between_batches_stops_and_never_archives_after_deadline(root, capsys):
    clock = Clock(AFTER_CLOSE)

    def expire(count, seconds):
        clock.t = utc(NEXT_OPEN)
    provider = FakeProvider("ANGEL_ONE")
    code, out = broad(capsys, root, Sources(names(6), provider=provider), "--benchmarks", "", "--batch-size", "2",
                      "--sleep-between-symbols", "0", "--sleep-between-batches", "1", clock=clock,
                      sleep=Sleeps(expire), fast=False)
    assert code == 2 and out["systemic_reasons"] == [R.CAPTURE_WINDOW_EXPIRED]
    assert provider.calls == ["S0000", "S0001"] and out["coverage"]["not_attempted"] == 4
    assert all(utc(r.available_at) < utc(NEXT_OPEN) for s in names(2) for r in verified(root, s))
    report = status(root, now="2026-10-06T10:00:00+05:30")
    assert report["latest_session"]["state"] == "PARTIAL" and report["status"] == "PARTIAL"
    assert "SESSION_WINDOW_CLOSED_WITH_MISSING_SYMBOLS" in report["partial_reasons"]
    late = FakeProvider("ANGEL_ONE")
    code, out = broad(capsys, root, Sources(names(6), provider=late), start="2026-10-06T10:00:00+05:30")
    assert code == 2 and out["systemic_reasons"] == [R.CAPTURE_WINDOW_EXPIRED] and not late.calls


def test_window_expiry_during_backoff_prevents_retry(root, capsys):
    clock = Clock(AFTER_CLOSE)

    def expire(count, seconds):
        clock.t = utc(NEXT_OPEN)
    provider = Flaky({"S0000": 1})
    code, out = broad(capsys, root, Sources(names(1), provider=provider), "--benchmarks", "",
                      "--retry-backoff-seconds", "1", "--sleep-between-symbols", "0", clock=clock,
                      sleep=Sleeps(expire), fast=False)
    assert code == 2 and provider.calls == ["S0000"] and out["systemic_reasons"] == [R.CAPTURE_WINDOW_EXPIRED]
    assert not verified(root, "S0000")


def test_unsettled_session_creates_no_plan_and_fetches_nothing(root, capsys):
    sources = Sources(names(3))
    code, out = broad(capsys, root, sources, start="2026-10-05T16:00:00+05:30")
    assert code == 2 and out["systemic_reasons"] == [R.SESSION_NOT_COMPLETED]
    assert not (root / "capture_plans").exists() and sources.universe_calls == 0 and not sources.provider.calls


# ---- benchmarks ------------------------------------------------------------------------------------------------

def test_benchmark_failure_is_visible_and_keeps_session_incomplete(root, capsys):
    provider = FakeProvider("ANGEL_ONE", data={"^NSEI": []})
    code, out = broad(capsys, root, Sources(names(3), provider=provider))
    cov = out["coverage"]
    assert code == 1 and cov["coverage_percent"] == 100.0 and not cov["complete"]
    assert cov["benchmarks"] == {"^NSEI": f"MISSING:{R.NO_SESSION_ROW}"} and cov["requested_symbols"] == 3
    report = status(root)
    assert report["status"] == "PARTIAL" and "REQUIRED_BENCHMARK_MISSING" in report["partial_reasons"]


# ---- checkpoint vs archive truth, corruption ----------------------------------------------------------------------

def partial_run(root, capsys, symbols=6):
    sources = Sources(names(symbols))
    code, out = broad(capsys, root, sources, "--batch-size", "2", "--max-batches", "1")
    assert code == 1
    return sources, out["plan"]["plan_hash"]


def test_forged_checkpoint_cannot_invent_completion(root, capsys):
    sources, plan_hash = partial_run(root, capsys)
    plans = session_store(root)
    checkpoint = plans.load_checkpoint(plan_hash)
    for symbol in names(6):
        checkpoint["symbols"][symbol] = {"attempts": 1, "first_attempt_at": "x", "last_attempt_at": "x",
                                         "last_outcome": "ARCHIVED", "last_reason": R.ARCHIVED, "last_batch": 0,
                                         "provider": "ANGEL_ONE", "last_run_attempt": 1}
    checkpoint["completed_batches"] = [0, 1, 2]
    plans.save_checkpoint(checkpoint)
    session = status(root)["latest_session"]
    assert session["captured_count"] == 2 and session["state"] == "IN_PROGRESS" and session["completed_batches"] == 1
    assert "CHECKPOINT_CLAIMS_CAPTURE_NOT_IN_ARCHIVE:S0002" in session["checkpoint_inconsistencies"]
    assert "CHECKPOINT_BATCH_NOT_COMPLETE_IN_ARCHIVE:1" in session["checkpoint_inconsistencies"]
    sources.provider = resumed = FakeProvider("ANGEL_ONE")
    code, out = broad(capsys, root, sources, "--batch-size", "2", start="2026-10-05T18:00:00+05:30")
    assert code == 0 and resumed.calls == names(6)[2:] and out["coverage"]["complete"]


def test_missing_checkpoint_is_reconstructed_from_archive(root, capsys):
    sources, plan_hash = partial_run(root, capsys)
    session_store(root).checkpoint_path(plan_hash).unlink()
    sources.provider = resumed = FakeProvider("ANGEL_ONE")
    code, out = broad(capsys, root, sources, "--batch-size", "2", start="2026-10-05T18:00:00+05:30")
    assert code == 0 and resumed.calls == names(6)[2:] and out["already_archived_skipped"] == 2
    assert out["notes"] == ["CHECKPOINT_MISSING_RECONSTRUCTED_FROM_ARCHIVE"]


@pytest.mark.parametrize("target", ["checkpoint", "plan", "activations", "activations_truncated"])
def test_corrupt_plan_state_fails_closed(root, capsys, target):
    sources, plan_hash = partial_run(root, capsys)
    plans = session_store(root)
    path = {"checkpoint": plans.checkpoint_path(plan_hash), "plan": plans.plan_path(plan_hash)}.get(
        target, plans.activations_path)
    data = path.read_bytes()
    if target == "activations_truncated":
        data = data[:-2]
    elif target == "activations":
        data = data.replace(b'"checksum":"', b'"checksum":"0', 1)
    else:
        data = data.replace(b"S0001", b"S0009", 1)
    path.write_bytes(data)
    sources.provider = resumed = FakeProvider("ANGEL_ONE")
    code, out = broad(capsys, root, sources, "--batch-size", "2", start="2026-10-05T18:00:00+05:30")
    assert code == 3 and out["outcome"] == br.PLAN_STATE_CORRUPT and not resumed.calls
    before = tree(root)
    assert status(root)["status"] == "CORRUPT" and tree(root) == before


def test_archive_corruption_before_run_blocks_everything(root, capsys):
    sources, _ = partial_run(root, capsys)
    path = ArchiveStore(root)._file(RecordType.BAR, "S0000")
    path.write_bytes(path.read_bytes().replace(b'"close":100.0', b'"close":101.0', 1))
    sources.provider = resumed = FakeProvider("ANGEL_ONE")
    code, out = broad(capsys, root, sources, "--batch-size", "2", start="2026-10-05T18:00:00+05:30")
    assert code == 3 and out["outcome"] == "ARCHIVE_CORRUPT" and not resumed.calls
    assert status(root)["status"] == "CORRUPT"


def test_archive_corruption_mid_run_stops_further_batches(root, capsys):
    class Corrupting(FakeProvider):
        def fetch(self, symbol, exchange, session, clock):
            if symbol == "S0002":
                path = root / "manifests.jsonl"
                path.write_bytes(path.read_bytes().replace(b'"manifest_hash":"', b'"manifest_hash":"0', 1))
            return super().fetch(symbol, exchange, session, clock)
    provider = Corrupting("ANGEL_ONE")
    code, out = broad(capsys, root, Sources(names(6), provider=provider), "--benchmarks", "", "--batch-size", "2")
    assert code == 3 and out["systemic_reasons"] == [R.ARCHIVE_CORRUPT]
    assert "S0004" not in provider.calls


# ---- single writer, secrets -----------------------------------------------------------------------------------------

def test_held_lock_blocks_broad_run_without_writing(root, capsys):
    process = holder(root)
    try:
        sources = Sources(names(3))
        code, out = broad(capsys, root, sources)
        assert code == 2 and out["outcome"] == "CAPTURE_ALREADY_RUNNING"
        assert not (root / "capture_plans").exists() and sources.universe_calls == 0 and not sources.provider.calls
    finally:
        finish(process)


def test_ops_log_and_output_contain_no_secrets(root, capsys, tmp_path, monkeypatch):
    for key in ("ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_PASSWORD", "ANGEL_TOTP_SECRET"):
        monkeypatch.setenv(key, SECRET)
    ops = tmp_path / "ops log.jsonl"
    code, out = broad(capsys, root, Sources(names(2)), "--ops-log", str(ops))
    assert code == 0 and SECRET not in ops.read_text(encoding="utf-8") + json.dumps(out)

    class Exploding(Sources):
        def adapter(self, name, benchmarks):
            raise RuntimeError(f"login failed for {SECRET}")
    code, out = broad(capsys, root, Exploding(names(2)), "--ops-log", str(ops), start="2026-10-05T18:00:00+05:30")
    assert code == 2 and out["systemic_reasons"] == [f"{R.INTERNAL_ERROR}:RuntimeError"]
    assert SECRET not in ops.read_text(encoding="utf-8") + json.dumps(out)
    assert len(ops.read_text(encoding="utf-8").splitlines()) == 2
    stored = b"".join(tree(root).values())
    assert SECRET.encode() not in stored and b"ANGEL_PASSWORD" not in stored


# ---- plan-only, missing export, status ---------------------------------------------------------------------------

def test_plan_only_writes_nothing_and_reports_resume_decision(root, capsys):
    sources = Sources(names(5))
    code, out = broad(capsys, root, sources, "--plan-only", "--batch-size", "2")
    assert code == 0 and out["outcome"] == "PLAN_ONLY" and out["would"] == "CREATE" and out["writes"] == "NONE"
    assert out["plan"]["batch_count"] == 3 and not root.exists() and not sources.provider.calls
    planned = out["plan"]["plan_hash"]
    assert broad(capsys, root, sources, "--batch-size", "2", "--max-batches", "1")[0] == 1
    before = tree(root)
    code, out = broad(capsys, root, sources, "--plan-only", "--batch-size", "2")
    assert out["would"] == "RESUME_FROZEN_PLAN" and out["plan"]["plan_hash"] == planned == out["active_plan_hash"]
    code, out = broad(capsys, root, sources, "--plan-only", "--batch-size", "3")
    assert out["would"] == "NEW_REVISION" and tree(root) == before


def test_plan_only_before_settlement_marks_not_capturable(root, capsys):
    code, out = broad(capsys, root, Sources(names(2)), "--plan-only", start="2026-10-05T16:00:00+05:30")
    assert code == 0 and out["capturable_now"] is False and out["not_capturable_reason"] == R.SESSION_NOT_COMPLETED
    assert not root.exists()


def test_missing_symbols_export_is_deterministic(root, capsys, tmp_path):
    provider = FakeProvider("ANGEL_ONE", data={"S0004": [], "S0001": []})
    target = tmp_path / "out dir" / "missing.txt"
    code, out = broad(capsys, root, Sources(names(6), provider=provider), "--output-missing", str(target))
    assert code == 1 and target.read_text(encoding="utf-8") == "S0001\nS0004\n"
    first = target.read_bytes()
    code, _ = broad(capsys, root, Sources(names(6), provider=FakeProvider("ANGEL_ONE", data={"S0004": [], "S0001": []})),
                    "--output-missing", str(target), start="2026-10-05T18:00:00+05:30")
    assert target.read_bytes() == first
    other = tmp_path / "status-missing.txt"
    assert bs.main(["--archive-root", str(root), "--now", "2026-10-05T18:00:00+05:30", "--output-missing", str(other)]) in {0, 1}
    capsys.readouterr()
    assert other.read_bytes() == first


def test_status_no_history_is_read_only(root):
    assert status(root)["status"] == "NO_HISTORY" and not root.exists()


def test_status_healthy_after_complete_session_and_text_format(root, capsys):
    assert broad(capsys, root, Sources(names(4)))[0] == 0
    report = status(root)
    session = report["latest_session"]
    assert report["status"] == "HEALTHY" and session["state"] == "COMPLETE"
    assert (session["captured_count"], session["expected_universe_count"], session["missing_count"]) == (4, 4, 0)
    assert report["lock"]["state"] == "FREE" and report["universe_kind"].startswith("CURRENT_OPERATIONAL")
    code = bs.main(["--archive-root", str(root), "--now", "2026-10-05T18:00:00+05:30", "--format", "text"])
    text = capsys.readouterr().out
    assert "captured 4/4 (100.0%)" in text and "status:" in text and code in {0, 1}


def test_status_detects_missed_session_as_stale(root, capsys):
    assert broad(capsys, root, Sources(names(2)), start="2026-10-01T17:00:00+05:30")[0] == 0
    report = status(root, now="2026-10-06T12:00:00+05:30")
    assert report["status"] == "STALE" and report["missed_sessions"] == ["2026-10-05"]
    assert bs.EXIT_CODES[report["status"]] == 1


# ---- scale ---------------------------------------------------------------------------------------------------------

def test_two_thousand_symbol_plan_and_resume_scale(root, capsys):
    symbols = names(2000)
    started = time.perf_counter()
    plan = make_plan(symbols, batch_size=50)
    assert plan.batch_count == 40 and time.perf_counter() - started < 10
    sources = Sources(symbols)
    code, out = broad(capsys, root, sources, "--batch-size", "50", "--max-batches", "4")
    assert code == 1 and out["coverage"]["verified_archived"] == 200
    started = time.perf_counter()
    code, out = broad(capsys, root, sources, "--batch-size", "50", "--plan-only")
    assert out["would"] == "RESUME_FROZEN_PLAN"
    report = status(root, now="2026-10-05T17:30:00+05:30")
    assert report["latest_session"]["captured_count"] == 200 and time.perf_counter() - started < 60


# ---- Windows scheduler -------------------------------------------------------------------------------------------

def test_fixed_list_schedule_is_byte_identical_to_master():
    # Compare canonical Git bytes, accounting for configured checkout filters (CRLF on Windows).
    path = "app/historical_data/capture_schedule.py"
    baseline = subprocess.check_output(["git", "rev-parse", f"{MASTER_BASELINE}:{path}"], cwd=ROOT).strip()
    current = subprocess.check_output(["git", "hash-object", f"--path={path}", path], cwd=ROOT).strip()
    assert current == baseline
    assert all("-BroadUniverse" not in t["arguments"] for t in capture_schedule.task_definitions(WINDOWS_REPO))


def test_broad_schedule_is_opt_in_angel_only_and_quotes_spaces():
    tasks = bsched.task_definitions(WINDOWS_REPO, batch_size=40, archive_root="D:\\arch ive\\root")
    repo = WINDOWS_REPO.rstrip("\\")
    assert [(t["name"], t["time_ist"]) for t in tasks] == list(capture_schedule.TASKS)
    for task in tasks:
        args = task["arguments"]
        assert f'-File "{repo}\\scripts\\windows\\run_daily_capture.ps1"' in args and f'-RepoRoot "{repo}"' in args
        assert "-BroadUniverse -BatchSize 40 -Provider ANGEL_ONE" in args and "-SymbolsFile" not in args
        assert '-ArchiveRoot "D:\\arch ive\\root"' in args and "-Benchmarks ^NSEI" in args and '\\"' not in args
        assert task["mode"] == "BROAD_UNIVERSE" and task["execution_limit_hours"] == bsched.EXECUTION_LIMIT_HOURS
    for bad in ({"provider": "YAHOO"}, {"batch_size": 0}, {"batch_size": 501}, {"batch_size": True},
                {"benchmarks": ["NIFTY"]}):
        with pytest.raises(ValueError):
            bsched.task_definitions(WINDOWS_REPO, **bad)


def test_broad_schedule_cli(capsys):
    assert bsched.main(["--repo-root", WINDOWS_REPO, "--provider", "YAHOO"]) == 2
    capsys.readouterr()
    assert bsched.main(["--repo-root", WINDOWS_REPO]) == 0
    assert "-BroadUniverse" in json.loads(capsys.readouterr().out)[0]["arguments"]


def test_installer_keeps_fixed_mode_default_and_gates_broad_mode():
    text = (ROOT / "scripts/windows/install_daily_capture_tasks.ps1").read_text(encoding="utf-8")
    assert '[string]$Provider = "YAHOO"' in text and "[switch]$BroadUniverse" in text
    assert '-BroadUniverse requires -Provider ANGEL_ONE' in text and "app.historical_data.broad_capture_schedule" in text
    assert "app.historical_data.capture_schedule" in text and "-ExecutionTimeLimit (New-TimeSpan -Hours $limitHours)" in text


@pytest.mark.skipif(PWSH is None or os.name == "nt", reason="needs PowerShell on a POSIX test host")
def test_run_script_broad_mode_needs_no_symbols_file_and_preserves_exit_code(tmp_path):
    repo = tmp_path / "repo with spaces"
    shutil.copytree(ROOT / "scripts/windows", repo / "scripts/windows")
    fake = repo / ".venv/bin/python"
    fake.parent.mkdir(parents=True)
    fake.write_text('#!/bin/sh\nfor a in "$@"; do echo "ARG[$a]"; done\nexit 1\n')
    fake.chmod(0o755)
    result = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File",
                             str(repo / "scripts/windows/run_daily_capture.ps1"), "-RepoRoot", str(repo),
                             "-BroadUniverse", "-BatchSize", "25", "-Provider", "ANGEL_ONE",
                             "-ArchiveRoot", "storage/historical_archive", "-LogDir", "logs/capture"],
                            capture_output=True, text=True, env={**os.environ, "ANGEL_PASSWORD": SECRET}, timeout=120)
    assert result.returncode == 1, result.stderr
    [log] = (repo / "logs/capture").glob("daily_capture_*.log")
    text = log.read_text(encoding="utf-8-sig")
    assert "ARG[app.historical_data.broad_capture_runner]" in text and "ARG[--symbols-file]" not in text
    assert "ARG[25]" in text and "ARG[ANGEL_ONE]" in text and "ARG[--benchmarks]" in text
    assert re.search(r"ARG\[.*logs/capture/broad_missing_\d{4}-\d{2}-\d{2}\.txt\]", text)
    assert f"ARG[{repo / 'storage/historical_archive'}]" in text and SECRET not in text + result.stdout


# ---- policy guards -----------------------------------------------------------------------------------------------

def test_broad_modules_have_no_trading_builtin_hash_or_direct_record_writes():
    for name in BROAD_MODULES:
        text = (ROOT / "app/historical_data" / name).read_text(encoding="utf-8")
        assert not re.search(r"place_?order|modify_?order|cancel_?order|placeOrder", text, re.I), name
        assert not re.search(r"(?<![\w.])hash\(", text), name
        assert '"records"' not in text and "MarketArchive(" not in text and ".append(records" not in text, name
        assert "yfinance" not in text and "YahooProvider" not in text, name


def test_provider_is_part_of_plan_identity_and_other_providers_are_rejected():
    plan = make_plan(names(3))
    assert plan.identity()["provider"] == "ANGEL_ONE"
    for provider in ("YAHOO", "FAKE"):
        with pytest.raises(ValueError):
            bp.plan_request(exchange="NSE", session_date=SESSION, provider=provider, benchmarks=["^NSEI"],
                            batch_size=5, limit=None, settlement_minutes=60)


def test_calendar_failure_blocks_before_plan_or_fetch(root, capsys, calendar_dir):
    (calendar_dir / "nse_calendar.json").unlink()
    sources = Sources(names(3))
    code, out = broad(capsys, root, sources)
    assert code == 2 and out["systemic_reasons"][0].startswith("CALENDAR")
    assert not (root / "capture_plans").exists() and sources.universe_calls == 0 and not sources.provider.calls
    assert status(root)["status"] == "NO_HISTORY" or status(root)["status"] == "BLOCKED"


def test_protected_production_code_unchanged_from_master():
    """Membership, corporate actions, sector PIT, scoring, discovery, forecast, valuation, technical, data."""
    protected = ["app/analysis", "app/backtesting", "app/catalysts", "app/config", "app/data", "app/discovery",
                 "app/forecasting", "app/fundamentals", "app/indicators", "app/news", "app/technical_v2",
                 "app/valuation", "app/historical_data", "scripts/windows/capture_common.ps1",
                 "scripts/windows/remove_daily_capture_tasks.ps1"]
    changed = subprocess.check_output(["git", "diff", "--name-only", MASTER_BASELINE, "--", *protected],
                                      cwd=ROOT).decode().split()
    allowed = {f"app/historical_data/{name}" for name in BROAD_MODULES} | {
        "app/historical_data/backfill_coordinator.py",
        "app/historical_data/nse_membership_verifier.py",
        "app/historical_data/sequence_verifier.py",
    }
    assert set(changed) <= allowed, sorted(set(changed) - allowed)


def test_existing_capture_and_archive_modules_unchanged_from_master():
    paths = ["app/historical_data/daily_bar_capture.py", "app/historical_data/capture_runner.py",
             "app/historical_data/capture_status.py", "app/historical_data/capture_lock.py",
             "app/historical_data/capture_schedule.py", "app/historical_data/store.py",
             "app/historical_data/market_archive.py", "app/historical_data/ingestion.py",
             "app/historical_data/models.py", "app/data", "app/backtesting", "app/analysis", "app/discovery",
             "app/forecasting", "app/valuation", "app/technical_v2"]
    changed = subprocess.check_output(["git", "diff", "--name-only", MASTER_BASELINE, "--", *paths], cwd=ROOT).decode()
    assert changed == ""
