from datetime import timedelta
import json
from pathlib import Path
import subprocess

import pandas as pd
import pytest

from app.backtesting.models import utc
from app.historical_data import ArchiveStore, RecordType, VerificationStatus
from app.historical_data import capture_runner
from app.historical_data import daily_bar_capture as capture_module
from app.historical_data.daily_bar_capture import (CaptureReason as R, CaptureUnavailable, DailyBarCapture,
    MarketDataProviderAdapter, Outcome, ProviderObservation, load_receipt, receipt_path)
from app.historical_data.market_archive import MarketArchive, bars_from_current_download
from app.data.providers.base import MarketDataProvider
from app.technical_v2.bars import BarContract

ROOT = Path(__file__).resolve().parents[1]
REAL_CALENDAR = json.loads((ROOT / "storage/exchange_calendars/nse_calendar.json").read_text(encoding="utf-8"))
BASELINE = "b281837"
SESSION = "2026-10-05"
AFTER_CLOSE = "2026-10-05T17:00:00+05:30"


@pytest.fixture(autouse=True)
def calendar_dir(tmp_path, monkeypatch):
    directory = tmp_path / "calendars"
    monkeypatch.setattr("app.data.calendar_cache.CACHE_DIR", directory)
    write_calendar(directory)
    return directory


def write_calendar(directory, **changes):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "nse_calendar.json").write_text(json.dumps({**REAL_CALENDAR, **changes}), encoding="utf-8")


class Clock:
    def __init__(self, start):
        self.t = utc(start)

    def __call__(self):
        self.t += timedelta(seconds=1)
        return self.t


def row(day, close=100., *, volume=1000., stamp=None, **changes):
    value = {"raw_timestamp": stamp or f"{day}T00:00:00", "open": close - .5, "high": close + 1,
             "low": close - 1, "close": close, "volume": volume}
    value.update(changes)
    return value


def rows(day=SESSION, close=100.):
    previous = (pd.Timestamp(day) - pd.offsets.BDay(1)).date().isoformat()
    return [row(previous, close - 1), row(day, close)]


class FakeProvider:
    def __init__(self, name="FAKE", data=None, errors=None, auth=None, clocks=None):
        self.name, self.data, self.errors, self.auth, self.clocks = name, data or {}, errors or {}, auth, clocks
        self.calls = []

    def preflight(self):
        if self.auth:
            raise CaptureUnavailable(self.auth, systemic=True)

    def fetch(self, symbol, exchange, session, clock):
        self.calls.append(symbol)
        started = clock()
        if symbol in self.errors:
            raise self.errors[symbol]
        data = self.data.get(symbol, rows(session.isoformat()))
        if callable(data):
            data = data()
        fetched = clock()
        if self.clocks:
            started, fetched = self.clocks
        return ProviderObservation(self.name, symbol, symbol + ".NS", "token-" + symbol, tuple(data), started, fetched,
                                   data_version="fake-v1")


def run(store, providers, start=AFTER_CLOSE, symbols=("TEST",), *, session_date=None, revision=1, **options):
    providers = providers if isinstance(providers, (list, tuple)) else [providers]
    return DailyBarCapture(store, providers, clock=Clock(start), **options).run(
        symbols, session_date=session_date, revision=revision)


def outcome(receipt, symbol="TEST"):
    result = next(r for r in receipt.results if r.symbol == symbol)
    return result.outcome, result.reason


def bars(store, symbol="TEST"):
    return store.read(RecordType.BAR, symbol) if symbol in store.keys(RecordType.BAR) else []


@pytest.fixture
def store(tmp_path):
    return ArchiveStore(tmp_path / "archive")


# ---- session / calendar safety ------------------------------------------------------------------------------

def test_completed_trading_day_capture_archives_verified_vintage(store):
    receipt = run(store, FakeProvider())
    assert outcome(receipt) == (Outcome.ARCHIVED, R.ARCHIVED) and receipt.status == "COMPLETED"
    [record] = bars(store)
    assert record.is_verified and record.event_date() == SESSION and record.close == 100.
    assert record.version == f"capture:FAKE:{SESSION}:r1" and record.price_basis == "FAKE_DAILY_AS_PUBLISHED"
    assert record.provenance["verification_basis"] == capture_module.VERIFICATION_BASIS


@pytest.mark.parametrize("start", ["2026-10-05T14:00:00+05:30", "2026-10-05T16:00:00+05:30"])
def test_open_or_unsettled_session_rejected(store, start):
    provider = FakeProvider()
    receipt = run(store, provider, start, session_date=SESSION)
    assert outcome(receipt) == (Outcome.REJECTED, R.SESSION_NOT_COMPLETED)
    assert receipt.status == "BLOCKED" and not provider.calls and not bars(store)


def test_settled_session_default_mode_never_falls_back_to_expired_previous_session(store):
    receipt = run(store, FakeProvider(), "2026-10-05T16:00:00+05:30")
    assert outcome(receipt) == (Outcome.REJECTED, R.SESSION_NOT_COMPLETED)


def test_holiday_session_is_never_archived(store):
    provider = FakeProvider()
    receipt = run(store, provider, "2026-10-02T18:00:00+05:30", session_date="2026-10-02")
    assert outcome(receipt) == (Outcome.REJECTED, R.NON_TRADING_DAY) and not bars(store) and not provider.calls


def test_default_mode_on_holiday_captures_previous_session_not_a_holiday_bar(store):
    receipt = run(store, FakeProvider(data={"TEST": rows("2026-10-01")}), "2026-10-02T18:00:00+05:30")
    assert receipt.session_date == "2026-10-01" and outcome(receipt)[0] == Outcome.ARCHIVED
    assert [r.event_date() for r in bars(store)] == ["2026-10-01"]


def test_missing_calendar_fails_closed(store, calendar_dir):
    (calendar_dir / "nse_calendar.json").unlink()
    receipt = run(store, FakeProvider())
    assert outcome(receipt) == (Outcome.REJECTED, R.CALENDAR_UNAVAILABLE) and not bars(store)


@pytest.mark.parametrize("changes", [{"verification_status": "PENDING"}, {"verified_at": "2027-01-01T00:00:00+05:30"},
                                     {"year": 2025}])
def test_stale_or_unverified_calendar_fails_closed(store, calendar_dir, changes):
    write_calendar(calendar_dir, **changes)
    receipt = run(store, FakeProvider())
    assert outcome(receipt)[1] in {R.CALENDAR_UNVERIFIED, R.CALENDAR_UNAVAILABLE} and not bars(store)


def special(open_time="18:00", close_time="19:15"):
    return {"special_sessions": [{"date": "2026-11-08", "type": "MUHURAT_TRADING", "open_time": open_time,
                                  "close_time": close_time}]}


def test_special_session_uses_special_session_times(store, calendar_dir):
    write_calendar(calendar_dir, **special())
    data = {"TEST": rows("2026-11-08")}
    early = run(store, FakeProvider(data=data), "2026-11-08T19:30:00+05:30")
    assert outcome(early) == (Outcome.REJECTED, R.SESSION_NOT_COMPLETED)
    late = run(store, FakeProvider(data=data), "2026-11-08T20:16:00+05:30")
    assert late.session_date == "2026-11-08" and outcome(late)[0] == Outcome.ARCHIVED
    assert late.session_close == "2026-11-08T19:15:00+05:30"


@pytest.mark.parametrize("start,session", [("2026-11-08T21:00:00+05:30", None), ("2026-11-06T17:00:00+05:30", None)])
def test_unscheduled_special_session_fails_closed(store, start, session):
    receipt = run(store, FakeProvider(data={"TEST": rows("2026-11-06")}), start, session_date=session)
    assert outcome(receipt) == (Outcome.REJECTED, R.SPECIAL_SESSION_UNSCHEDULED) and not bars(store)


def test_capture_window_closes_when_next_session_opens(store):
    receipt = run(store, FakeProvider(), "2026-10-06T09:15:00+05:30", session_date=SESSION)
    assert outcome(receipt) == (Outcome.REJECTED, R.NOT_LATEST_SESSION) or outcome(receipt)[1] == R.CAPTURE_WINDOW_EXPIRED
    before_open = run(store, FakeProvider(), "2026-10-06T09:00:00+05:30")
    assert before_open.session_date == SESSION and outcome(before_open)[0] == Outcome.ARCHIVED


# ---- provider row validation ---------------------------------------------------------------------------------

@pytest.mark.parametrize("data,expected", [
    ([row("2026-10-01"), row("2026-10-02")], (Outcome.REJECTED, R.STALE_RESPONSE)),
    ([row(SESSION), row("2026-10-06")], (Outcome.REJECTED, R.FUTURE_ROW)),
    ([row(SESSION, stamp="2026-10-05T09:15:00+05:30")], (Outcome.REJECTED, R.AMBIGUOUS_TIMESTAMP)),
    ([row(SESSION, stamp="not-a-date")], (Outcome.REJECTED, R.AMBIGUOUS_TIMESTAMP)),
    ([row(SESSION, 100.), row(SESSION, 101.)], (Outcome.REJECTED, R.AMBIGUOUS_ROWS)),
    ([], (Outcome.UNAVAILABLE, R.NO_SESSION_ROW)),
])
def test_stale_wrong_date_or_ambiguous_provider_response_rejected(store, data, expected):
    assert outcome(run(store, FakeProvider(data={"TEST": data}))) == expected and not bars(store)


@pytest.mark.parametrize("field", ["open", "high", "low", "close"])
def test_incomplete_ohlc_rejected(store, field):
    receipt = run(store, FakeProvider(data={"TEST": [{**row(SESSION), field: None}]}))
    assert outcome(receipt) == (Outcome.REJECTED, R.INCOMPLETE_OHLC) and not bars(store)


@pytest.mark.parametrize("changes", [{"high": 90.}, {"low": 120.}, {"close": -1., "open": -1.5}, {"volume": -5.}])
def test_impossible_ohlc_rejected(store, changes):
    receipt = run(store, FakeProvider(data={"TEST": [row(SESSION, **changes)]}))
    assert outcome(receipt) == (Outcome.REJECTED, R.IMPOSSIBLE_OHLC) and not bars(store)


def test_volume_may_be_unavailable_for_indices(store):
    receipt = run(store, FakeProvider(data={"^NSEI": [row(SESSION, volume=None)]}), symbols=("^NSEI",))
    assert outcome(receipt, "^NSEI")[0] == Outcome.ARCHIVED and bars(store, "^NSEI")[0].volume is None


# ---- clocks ---------------------------------------------------------------------------------------------------

def test_acquisition_timestamp_becomes_observed_at_and_available_at_follows_verification(store):
    receipt = run(store, FakeProvider())
    [record], result = bars(store), receipt.results[0]
    assert record.observed_at.isoformat() == result.observed_at
    assert utc(result.fetch_started_at) < record.observed_at <= record.available_at
    assert record.observed_at == utc("2026-10-05T17:00:03+05:30")
    assert record.available_at == utc(result.available_at) <= utc(receipt.finished_at)


def test_available_at_is_never_backdated_to_exchange_close(store):
    run(store, FakeProvider(), "2026-10-05T22:00:00+05:30")
    [record] = bars(store)
    close = utc("2026-10-05T15:30:00+05:30")
    assert record.available_at > close + timedelta(hours=6) and record.observed_at > close + timedelta(hours=6)
    assert pd.Timestamp(record.event_time) != record.available_at


def test_provider_clock_before_settled_close_rejected(store):
    clocks = (utc("2026-10-05T15:40:00+05:30"), utc("2026-10-05T15:41:00+05:30"))
    receipt = run(store, FakeProvider(clocks=clocks))
    assert outcome(receipt) == (Outcome.REJECTED, R.CLOCK_INVALID) and not bars(store)


def test_current_historical_download_is_not_promoted(store):
    frame = pd.DataFrame({"Open": [99.5, 100.5], "High": [101., 102.], "Low": [98., 99.], "Close": [100., 101.],
                          "Volume": [1., 1.]}, index=pd.to_datetime(["2026-09-30", "2026-10-01"]))
    MarketArchive(store).ingest(bars_from_current_download("TEST", frame, exchange="NSE", source="FAKE"),
                                source="FAKE", now=utc(AFTER_CLOSE))
    blocked = run(store, FakeProvider(), session_date="2026-10-01")
    assert outcome(blocked) == (Outcome.REJECTED, R.NOT_LATEST_SESSION)
    run(store, FakeProvider(data={"TEST": [row("2026-10-01", 101.), row(SESSION, 103.)]}))
    status = {r.event_date(): r.verification_status for r in bars(store)}
    assert status == {"2026-09-30": VerificationStatus.CURRENT_ONLY_UNVERIFIED,
                      "2026-10-01": VerificationStatus.CURRENT_ONLY_UNVERIFIED,
                      SESSION: VerificationStatus.VERIFIED_POINT_IN_TIME}


# ---- idempotency / vintages ------------------------------------------------------------------------------------

def test_first_run_archives_and_exact_rerun_is_duplicate(store):
    assert outcome(run(store, FakeProvider()))[0] == Outcome.ARCHIVED
    path = store._file(RecordType.BAR, "TEST")
    before = path.read_bytes()
    second = run(store, FakeProvider(), "2026-10-05T19:00:00+05:30")
    assert outcome(second) == (Outcome.DUPLICATE, R.DUPLICATE) and second.status == "COMPLETED"
    assert path.read_bytes() == before and len(bars(store)) == 1 and not store.quarantined(RecordType.BAR)


def test_same_identity_different_ohlc_conflicts_without_overwrite(store):
    run(store, FakeProvider())
    before = bars(store)
    receipt = run(store, FakeProvider(data={"TEST": rows(close=105.)}), "2026-10-05T19:00:00+05:30")
    assert outcome(receipt) == (Outcome.CONFLICT, R.VERSION_CONFLICT) and receipt.conflicts == ("TEST",)
    assert bars(store) == before


def contract(when):
    return BarContract("1d", utc(when), "SESSION_DATE", "STRICT_REPLAY", "NSE", "FAKE")


def test_later_provider_revision_needs_explicit_identity_and_stays_invisible_earlier(store):
    run(store, FakeProvider())
    revised = run(store, FakeProvider(data={"TEST": rows(close=105.)}), "2026-10-05T20:00:00+05:30", revision=2)
    assert outcome(revised)[0] == Outcome.ARCHIVED and len(bars(store)) == 2
    archive = MarketArchive(store).to_bar_archive("TEST")
    assert archive.as_of(contract("2026-10-05T18:00:00+05:30"))["Close"].iloc[-1] == 100.
    assert archive.as_of(contract("2026-10-05T21:00:00+05:30"))["Close"].iloc[-1] == 105.
    again = run(store, FakeProvider(data={"TEST": rows(close=105.)}), "2026-10-05T21:00:00+05:30", revision=3)
    assert outcome(again)[0] == Outcome.DUPLICATE and len(bars(store)) == 2


def capture_days(store, days, **options):
    for day in days:
        run(store, FakeProvider(data={"TEST": rows(day, 100. + int(day[-2:]))}), f"{day}T17:00:00+05:30", **options)


def test_future_vintage_invisible_and_visible_after_available_at(store):
    capture_days(store, ["2026-10-05", "2026-10-06", "2026-10-07"])
    archive = MarketArchive(store).to_bar_archive("TEST")
    before = archive.as_of(contract("2026-10-07T16:59:00+05:30"))
    assert [d.date().isoformat() for d in before.index] == ["2026-10-05", "2026-10-06"]
    assert (before["available_at"].map(pd.Timestamp) <= pd.Timestamp(utc("2026-10-07T16:59:00+05:30"))).all()
    after = archive.as_of(contract("2026-10-07T17:01:00+05:30"))
    assert after.index[-1].date().isoformat() == "2026-10-07" and after["Close"].iloc[-1] == 107.
    pd.testing.assert_frame_equal(after.iloc[:2].drop(columns=["completed"]), before.drop(columns=["completed"]),
                                  check_freq=False)


def test_replay_consumes_captured_verified_vintages(store):
    from app.backtesting.archives import FeatureArchive
    capture_days(store, ["2026-10-05", "2026-10-06"])
    item = MarketArchive(store).to_bar_archive("TEST")
    assert item.revision_status == "VERIFIED_ARCHIVED_VERSIONS"
    frame = FeatureArchive([item]).bars("TEST").as_of(contract("2026-10-07T12:00:00+05:30"))
    assert list(frame["Close"]) == [105., 106.] and frame.attrs["availability_basis"] == "OBSERVED_VERSIONED"


# ---- providers -----------------------------------------------------------------------------------------------

def test_primary_unavailable_creates_no_fake_or_fallback_data(store):
    verifier = FakeProvider("BACKUP")
    receipt = run(store, [FakeProvider(errors={"TEST": CaptureUnavailable(R.PROVIDER_UNAVAILABLE)}), verifier])
    assert outcome(receipt) == (Outcome.UNAVAILABLE, R.PROVIDER_UNAVAILABLE) and not verifier.calls
    assert not bars(store) and receipt.results[0].close is None


def test_primary_auth_unavailable_blocks_batch(store):
    provider = FakeProvider(auth=R.PROVIDER_AUTH_UNAVAILABLE)
    receipt = run(store, provider, symbols=("AAA", "BBB"))
    assert receipt.status == "BLOCKED" and receipt.systemic_reasons == (R.PROVIDER_AUTH_UNAVAILABLE,)
    assert {r.outcome for r in receipt.results} == {Outcome.UNAVAILABLE} and not provider.calls


def test_provider_wide_outage_is_visible(store):
    error = CaptureUnavailable(R.PROVIDER_UNAVAILABLE)
    receipt = run(store, FakeProvider(errors={"AAA": error, "BBB": error}), symbols=("AAA", "BBB"))
    assert R.PROVIDER_WIDE_FAILURE in receipt.systemic_reasons and receipt.status == "BLOCKED"


def test_provider_disagreement_fails_closed_and_preserves_both_observations(store):
    receipt = run(store, [FakeProvider("A"), FakeProvider("B", data={"TEST": rows(close=101.)})])
    assert outcome(receipt) == (Outcome.CONFLICT, R.PROVIDER_DISAGREEMENT) and not bars(store)
    observed = json.loads(receipt.results[0].observations_json)
    assert [(o["provider"], o["close"]) for o in observed] == [("A", 100.), ("B", 101.)]


@pytest.mark.parametrize("delta,expected", [(0.01, Outcome.ARCHIVED), (-0.01, Outcome.ARCHIVED),
                                            (0.02, Outcome.CONFLICT), (0.5, Outcome.CONFLICT)])
def test_rounding_only_tolerance_is_deterministic(store, delta, expected):
    verifier = FakeProvider("B", data={"TEST": rows(close=100. + delta)})
    receipt = run(store, [FakeProvider("A"), verifier])
    assert outcome(receipt)[0] == expected
    if expected == Outcome.ARCHIVED:
        [record] = bars(store)
        assert record.close == 100. and record.provenance["corroborated_by"] == ["B"]


def test_verifier_unavailable_is_warning_unless_corroboration_required(store, tmp_path):
    down = FakeProvider("B", errors={"TEST": CaptureUnavailable(R.PROVIDER_UNAVAILABLE)})
    receipt = run(store, [FakeProvider("A"), down])
    assert outcome(receipt)[0] == Outcome.ARCHIVED
    assert bars(store)[0].warnings == (f"{R.CORROBORATION_UNAVAILABLE}:B",)
    strict = run(ArchiveStore(tmp_path / "strict"), [FakeProvider("A"), down], require_corroboration=True)
    assert outcome(strict) == (Outcome.UNAVAILABLE, R.CORROBORATION_UNAVAILABLE)
    unauthenticated = run(ArchiveStore(tmp_path / "auth"), [FakeProvider("A"), FakeProvider("C", auth=R.PROVIDER_AUTH_UNAVAILABLE)])
    assert outcome(unauthenticated)[0] == Outcome.ARCHIVED
    assert unauthenticated.provider_failures == {"C": R.PROVIDER_AUTH_UNAVAILABLE}


def test_one_symbol_failure_does_not_abort_others(store):
    provider = FakeProvider(errors={"BBB": RuntimeError("boom")}, data={"CCC": [row(SESSION, high=1.)]})
    receipt = run(store, provider, symbols=("AAA", "BBB", "CCC", "DDD"))
    assert [r.outcome for r in receipt.results] == [Outcome.ARCHIVED, Outcome.UNAVAILABLE, Outcome.REJECTED,
                                                    Outcome.ARCHIVED]
    assert receipt.status == "PARTIAL" and receipt.counts == {"ARCHIVED": 2, "DUPLICATE": 0, "REJECTED": 1,
                                                               "UNAVAILABLE": 1, "CONFLICT": 0}


def test_invalid_symbol_isolated(store):
    receipt = run(store, FakeProvider(), symbols=("TEST", "bad symbol!"))
    assert outcome(receipt, "BAD SYMBOL!") == (Outcome.REJECTED, R.INVALID_SYMBOL)
    assert outcome(receipt)[0] == Outcome.ARCHIVED


def test_systemic_calendar_failure_blocks_whole_batch(store, calendar_dir):
    write_calendar(calendar_dir, verification_status="PENDING")
    provider = FakeProvider()
    receipt = run(store, provider, symbols=("AAA", "BBB", "CCC"))
    assert receipt.status == "BLOCKED" and receipt.systemic_reasons == (R.CALENDAR_UNVERIFIED,)
    assert not provider.calls and not store.keys(RecordType.BAR)


# ---- receipts --------------------------------------------------------------------------------------------------

def test_symbol_order_does_not_affect_output(tmp_path):
    a = run(ArchiveStore(tmp_path / "a"), FakeProvider(), symbols=("CCC", "AAA", "BBB"))
    b = run(ArchiveStore(tmp_path / "b"), FakeProvider(), symbols=("BBB", "CCC", "AAA"))
    assert a.to_dict() == b.to_dict() and a.requested_symbols == ("AAA", "BBB", "CCC")
    for symbol in ("AAA", "BBB", "CCC"):
        assert (ArchiveStore(tmp_path / "a")._file(RecordType.BAR, symbol).read_bytes()
                == ArchiveStore(tmp_path / "b")._file(RecordType.BAR, symbol).read_bytes())


def strip_clock_fields(value):
    drop = {"run_id", "started_at", "finished_at", "fetch_started_at", "observed_at", "available_at", "record_hash",
            "archive_manifest_id", "observations_json"}
    if isinstance(value, dict):
        return {k: strip_clock_fields(v) for k, v in value.items() if k not in drop}
    if isinstance(value, list):
        return [strip_clock_fields(v) for v in value]
    return value


def test_receipt_deterministic_except_run_clocks_and_ids(tmp_path):
    a = run(ArchiveStore(tmp_path / "a"), FakeProvider(), symbols=("AAA", "BBB"))
    b = run(ArchiveStore(tmp_path / "b"), FakeProvider(), "2026-10-05T18:42:00+05:30", symbols=("AAA", "BBB"))
    assert a.run_id != b.run_id and strip_clock_fields(a.to_dict()) == strip_clock_fields(b.to_dict())
    path = receipt_path(tmp_path / "a", a)
    assert load_receipt(path) == a and path.parent.name == "capture_runs"


def test_receipt_tampering_detected(store):
    receipt = run(store, FakeProvider())
    path = receipt_path(store.root, receipt)
    path.write_text(path.read_text().replace('"ARCHIVED"', '"DUPLICATE"', 1))
    with pytest.raises(ValueError, match="Capture receipt checksum mismatch"):
        load_receipt(path)


def test_secrets_never_appear_in_receipt_or_archive(store, monkeypatch):
    secret = "SECRET-TOKEN-0123456789"
    for name in ("ANGEL_API_KEY", "ANGEL_CLIENT_CODE", "ANGEL_MPIN", "ANGEL_TOTP_SECRET"):
        monkeypatch.setenv(name, secret)

    class LeakyProvider(MarketDataProvider):
        name, supports_live_data = "LEAKY", False

        def timestamp_convention(self, interval):
            return "SESSION_DATE"

        def _ensure_authenticated(self):
            return None

        def get_ohlcv(self, ticker, period="1y", interval="1d"):
            if ticker == "BBB.NS":
                raise RuntimeError(f"auth failed jwt={secret}")
            return pd.DataFrame({"Open": [99.5], "High": [101.], "Low": [99.], "Close": [100.], "Volume": [1.]},
                                index=pd.to_datetime([SESSION]))

    receipt = run(store, [MarketDataProviderAdapter(LeakyProvider()),
                          FakeProvider("AUTHLESS", auth=R.PROVIDER_AUTH_UNAVAILABLE)], symbols=("AAA", "BBB"))
    assert outcome(receipt, "AAA")[0] == Outcome.ARCHIVED and outcome(receipt, "BBB")[0] == Outcome.UNAVAILABLE
    text = "".join(p.read_text(encoding="utf-8") for p in store.root.rglob("*") if p.is_file())
    assert secret not in text and "jwt" not in text


# ---- adapters / benchmark ------------------------------------------------------------------------------------

class FrameProvider(MarketDataProvider):
    supports_live_data = False

    def __init__(self, frame=None, name="FRAMES", convention="SESSION_DATE", auth_error=None):
        self._name, self.frame, self.convention, self.auth_error, self.tickers = name, frame, convention, auth_error, []

    @property
    def name(self):
        return self._name

    def timestamp_convention(self, interval):
        return self.convention

    def get_ohlcv(self, ticker, period="1y", interval="1d"):
        self.tickers.append((ticker, period, interval))
        return self.frame


def frame(days=("2026-10-01", SESSION), multi=False):
    data = pd.DataFrame({"Open": [99.5] * len(days), "High": [101.] * len(days), "Low": [99.] * len(days),
                         "Close": [100.] * len(days), "Volume": [0.] * len(days)}, index=pd.to_datetime(list(days)))
    if multi:
        data.columns = pd.MultiIndex.from_product([data.columns, ["^NSEI"]])
    return data


def test_benchmark_capture_uses_explicit_mapping_only(store):
    provider = FrameProvider(frame(multi=True))
    adapter = MarketDataProviderAdapter(provider)
    receipt = run(store, adapter, symbols=("^NSEI", "^MADEUP", "RELIANCE"))
    assert outcome(receipt, "^NSEI")[0] == Outcome.ARCHIVED and bars(store, "^NSEI")[0].close == 100.
    assert outcome(receipt, "^MADEUP") == (Outcome.UNAVAILABLE, R.INSTRUMENT_UNMAPPED)
    assert [t[0] for t in provider.tickers] == ["RELIANCE.NS", "^NSEI"]
    assert {t[1:] for t in provider.tickers} == {("5d", "1d")}


def test_adapter_requires_session_date_convention_and_auth(store, tmp_path):
    receipt = run(store, MarketDataProviderAdapter(FrameProvider(frame(), convention="START")))
    assert receipt.systemic_reasons == (R.PROVIDER_CONVENTION_UNKNOWN,) and not bars(store)

    class Unauthenticated(FrameProvider):
        def _ensure_authenticated(self):
            raise ValueError("Missing Angel One settings")
    blocked = run(ArchiveStore(tmp_path / "b"), MarketDataProviderAdapter(Unauthenticated(frame())))
    assert blocked.systemic_reasons == (R.PROVIDER_AUTH_UNAVAILABLE,)


def test_adapter_preserves_nan_close_as_incomplete(store):
    data = frame()
    data.loc[pd.Timestamp(SESSION), "Close"] = float("nan")
    assert outcome(run(store, MarketDataProviderAdapter(FrameProvider(data)))) == (Outcome.REJECTED, R.INCOMPLETE_OHLC)


# ---- storage integrity ---------------------------------------------------------------------------------------

def test_archive_checksum_valid_and_corruption_blocks_capture(store):
    run(store, FakeProvider(), symbols=("AAA", "BBB"))
    assert store.verify()["bar_version"] == 2
    manifest = store.manifests()[-1]
    assert manifest.verification_status == "VERIFIED_POINT_IN_TIME" and manifest.accepted_count == 2
    path = store._file(RecordType.BAR, "AAA")
    path.write_bytes(path.read_bytes().replace(b'"close":100.0', b'"close":101.0', 1))
    receipt = run(store, FakeProvider(), "2026-10-05T19:00:00+05:30", symbols=("AAA", "BBB"))
    assert receipt.systemic_reasons == (R.ARCHIVE_CORRUPT,) and receipt.status == "BLOCKED"


def test_cli_job_decides_eligibility_and_writes_receipt(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(capture_module, "utc_now", Clock(AFTER_CLOSE))
    monkeypatch.setattr(capture_runner, "adapter", lambda name, benchmarks: FakeProvider(name))
    root = tmp_path / "archive"
    assert capture_runner.main(["--symbols", "TCS,RELIANCE", "--benchmarks", "^NSEI", "--archive-root", str(root)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["counts"]["ARCHIVED"] == 3 and printed["session_date"] == SESSION
    assert load_receipt(printed["receipt"]).requested_symbols == ("RELIANCE", "TCS", "^NSEI")
    monkeypatch.setattr(capture_module, "utc_now", Clock("2026-10-05T12:00:00+05:30"))
    assert capture_runner.main(["--symbols", "TCS", "--archive-root", str(root)]) == 2


def test_cli_unknown_provider_blocks_without_fallback(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(capture_module, "utc_now", Clock(AFTER_CLOSE))
    assert capture_runner.main(["--symbols", "TCS", "--provider", "NOPE", "--archive-root", str(tmp_path)]) == 2
    assert json.loads(capsys.readouterr().out)["systemic_reasons"] == [R.PROVIDER_UNAVAILABLE]


# ---- production policies untouched --------------------------------------------------------------------------

def unchanged(*paths):
    names = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", BASELINE, *paths], cwd=ROOT).decode().split()
    assert names
    for name in names:
        old = subprocess.check_output(["git", "show", f"{BASELINE}:{name}"], cwd=ROOT)
        assert (ROOT / name).read_bytes().replace(b"\r\n", b"\n") == old.replace(b"\r\n", b"\n"), name


def test_technical_v2_unchanged():
    unchanged("app/technical_v2")


def test_decision_weights_unchanged():
    unchanged("app/analysis/decision_engine.py", "app/analysis/risk_engine.py")


def test_discovery_weights_unchanged():
    unchanged("app/discovery")


def test_forecast_formula_and_weights_unchanged():
    unchanged("app/forecasting")


def test_valuation_policy_unchanged():
    unchanged("app/valuation")


def test_data_providers_backtesting_and_archive_core_unchanged():
    unchanged("app/data", "app/backtesting", "app/fundamentals", "app/historical_data/models.py",
              "app/historical_data/validation.py", "app/historical_data/ingestion.py", "app/historical_data/store.py",
              "app/historical_data/market_archive.py", "app/historical_data/manifests.py")


# ---- settlement-delay trust policy ---------------------------------------------------------------------------

@pytest.mark.parametrize("delay", [timedelta(0), timedelta(minutes=-5), timedelta(minutes=59, seconds=59), 30, None])
def test_delay_below_policy_minimum_fails_before_provider_call_or_write(store, delay):
    provider = FakeProvider()
    with pytest.raises(ValueError, match="settlement delay"):
        run(store, provider, settlement_delay=delay)
    assert not provider.calls and not store.root.exists()


def test_resolve_session_rejects_weakened_delay():
    with pytest.raises(ValueError, match="settlement delay"):
        capture_module.resolve_session("NSE", utc(AFTER_CLOSE), settlement_delay=timedelta(minutes=1))


def test_default_delay_is_policy_minimum():
    assert capture_module.SETTLEMENT_DELAY == capture_module.MIN_VERIFIED_SETTLEMENT_DELAY == timedelta(minutes=60)
    assert capture_runner.parse_args(["--symbols", "TCS"]).settlement_minutes == 60


@pytest.mark.parametrize("start,expected", [("2026-10-05T16:29:58+05:30", Outcome.REJECTED),
                                            ("2026-10-05T16:29:59+05:30", Outcome.ARCHIVED)])
def test_exactly_sixty_minutes_after_close_is_allowed(store, start, expected):
    receipt = run(store, FakeProvider(), start)
    assert outcome(receipt)[0] == expected
    if expected == Outcome.ARCHIVED:
        assert bars(store)[0].observed_at >= utc("2026-10-05T16:30:00+05:30")
    else:
        assert outcome(receipt)[1] == R.SESSION_NOT_COMPLETED and not bars(store)


@pytest.mark.parametrize("start,expected", [("2026-10-05T16:59:58+05:30", Outcome.REJECTED),
                                            ("2026-10-05T16:59:59+05:30", Outcome.ARCHIVED)])
def test_larger_conservative_delay_is_allowed(store, start, expected):
    receipt = run(store, FakeProvider(), start, settlement_delay=timedelta(minutes=90))
    assert outcome(receipt)[0] == expected and receipt.settlement_delay_minutes == 90


@pytest.mark.parametrize("start,expected", [("2026-11-08T20:14:58+05:30", Outcome.REJECTED),
                                            ("2026-11-08T20:14:59+05:30", Outcome.ARCHIVED)])
def test_special_session_uses_special_close_plus_same_minimum(store, calendar_dir, start, expected):
    write_calendar(calendar_dir, **special())
    receipt = run(store, FakeProvider(data={"TEST": rows("2026-11-08")}), start)
    assert outcome(receipt)[0] == expected
    if expected == Outcome.ARCHIVED:
        assert receipt.session_date == "2026-11-08" and receipt.session_close == "2026-11-08T19:15:00+05:30"
    else:
        assert outcome(receipt)[1] == R.SESSION_NOT_COMPLETED and not bars(store)


@pytest.mark.parametrize("minutes", ["0", "-5", "59", "59.99", "nan", "inf", "-inf", "abc"])
def test_cli_cannot_weaken_delay_and_fails_before_provider_or_archive(tmp_path, monkeypatch, minutes):
    calls = []
    monkeypatch.setattr(capture_module, "utc_now", Clock(AFTER_CLOSE))
    monkeypatch.setattr(capture_runner, "adapter", lambda name, benchmarks: calls.append(name) or FakeProvider(name))
    root = tmp_path / "archive"
    with pytest.raises(SystemExit) as raised:
        capture_runner.main(["--symbols", "TCS", "--archive-root", str(root), f"--settlement-minutes={minutes}"])
    assert raised.value.code == 2 and not calls and not root.exists()


@pytest.mark.parametrize("minutes,archived", [("60", 1), ("90", 0)])
def test_cli_accepts_minimum_and_conservative_delay(tmp_path, monkeypatch, capsys, minutes, archived):
    monkeypatch.setattr(capture_module, "utc_now", Clock("2026-10-05T16:45:00+05:30"))
    monkeypatch.setattr(capture_runner, "adapter", lambda name, benchmarks: FakeProvider(name))
    code = capture_runner.main(["--symbols", "TCS", "--archive-root", str(tmp_path), "--settlement-minutes", minutes])
    printed = json.loads(capsys.readouterr().out)
    assert printed["counts"]["ARCHIVED"] == archived and code == (0 if archived else 2)


@pytest.mark.parametrize("start", ["2026-10-05T15:31:00+05:30", "2026-10-05T16:00:00+05:30",
                                   "2026-10-05T16:29:58+05:30"])
def test_verified_vintage_cannot_be_produced_before_regular_close_plus_minimum(store, start):
    provider = FakeProvider()
    receipt = run(store, provider, start)
    assert outcome(receipt) == (Outcome.REJECTED, R.SESSION_NOT_COMPLETED)
    assert not provider.calls and not bars(store) and receipt.counts["ARCHIVED"] == 0


def test_every_archived_vintage_starts_fetch_at_or_after_close_plus_minimum(store):
    receipt = run(store, FakeProvider(), "2026-10-05T16:29:59+05:30", symbols=("AAA", "BBB", "CCC"))
    minimum = utc("2026-10-05T15:30:00+05:30") + capture_module.MIN_VERIFIED_SETTLEMENT_DELAY
    assert receipt.counts["ARCHIVED"] == 3
    for result in receipt.results:
        assert utc(result.fetch_started_at) >= minimum and utc(result.observed_at) >= minimum
