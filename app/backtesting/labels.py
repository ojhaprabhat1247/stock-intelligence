"""Future prices are loaded here, only after the caller freezes predictions."""
from dataclasses import replace
from datetime import timedelta
from math import isclose

from app.technical_v2.bars import BarContract, eligible_bars, is_trading_day, session_bounds, timestamp
from .archives import BarArchive, read_frame
from .models import ReplaySnapshot, ForwardOutcome, canonical, utc
from .policy import LABEL_POLICY


class OutcomeStore:
    """Separate read capability; never supplied to prepare_context or replay."""
    def __init__(self, archives):
        self._archives = {a.symbol: a for a in archives}

    def load(self, symbol):
        return self._archives[symbol]

    def identity(self):
        return {symbol: archive.content_hash for symbol, archive in sorted(self._archives.items())}


def _observed_prices(archive, as_of, exchange):
    if not isinstance(archive, BarArchive):
        raise ValueError("Outcome BarArchive required")
    # Current observed vintages are allowed for labels, but never backdated.
    return eligible_bars(read_frame(archive.rows_json), BarContract("1d", as_of, "SESSION_DATE",
        "STRICT_REPLAY", exchange, archive.source))


def expected_sessions(after, as_of, exchange, limit):
    start = timestamp(after).date() + timedelta(days=1)
    last = timestamp(as_of).date()
    dates = []
    while start <= last and len(dates) < limit:
        if is_trading_day(start, exchange) and utc(session_bounds(start, exchange)[1]) <= as_of:
            dates.append(start)
        start += timedelta(days=1)
    return dates


def realized_class(value, threshold):
    return "UPSIDE" if value >= threshold else "DOWNSIDE" if value <= -threshold else "NEUTRAL"


def build_labels(snapshot, store, *, as_of, benchmark="^NSEI", policy=LABEL_POLICY):
    if not isinstance(snapshot, ReplaySnapshot):
        raise TypeError("Frozen ReplaySnapshot required before loading forward prices")
    payload = snapshot.payload()
    as_of, at = utc(as_of), utc(payload["evaluation_time"])
    if as_of < at:
        raise ValueError("Label observation precedes prediction")
    defaults = dict(snapshot_id=snapshot.snapshot_id, symbol=payload["symbol"], evaluation_time=at,
        policy_version=policy.version)
    def missing(reason):
        return tuple(ForwardOutcome(**defaults, horizon=h.name, sessions=h.sessions, reason=reason) for h in policy.horizons)
    if payload["interval"] != "1d":
        return missing("INTRADAY_FORWARD_LABELS_NOT_IMPLEMENTED")
    ref = payload["reference"]
    if not ref.get("comparable_prices_verified"):
        return missing("PRICE_BASIS_COMPARABILITY_UNVERIFIED")
    archive = store.load(payload["symbol"])
    if archive.price_basis != ref["price_basis"] or not archive.comparable_prices_verified:
        return missing("OUTCOME_PRICE_BASIS_MISMATCH")
    frame = _observed_prices(archive, as_of, payload["exchange"])
    anchor_date = timestamp(ref["as_of"]).date()
    by_date = {t.date(): row for t, row in frame.iterrows()}
    anchor = by_date.get(anchor_date)
    if anchor is None or not isclose(float(anchor.Close), ref["price"], rel_tol=1e-10):
        return missing("ANCHOR_PRICE_REVISED_OR_UNAVAILABLE")
    # Reject a stale reference instead of counting pre-prediction sessions as future.
    if expected_sessions(ref["as_of"], at, payload["exchange"], 1):
        return missing("REFERENCE_NOT_LATEST_COMPLETED_SESSION")
    dates = expected_sessions(at, as_of, payload["exchange"], max(h.sessions for h in policy.horizons))
    market, market_archive, market_error = {}, None, None
    market_ref = payload.get("benchmark_reference")
    if market_ref and market_ref.get("comparable_prices_verified"):
        try:
            market_archive = store.load(benchmark)
            if market_archive.price_basis != market_ref["price_basis"] or not market_archive.comparable_prices_verified:
                raise ValueError("Benchmark price basis mismatch")
            market_frame = _observed_prices(market_archive, as_of, payload["exchange"])
            market = {t.date(): row for t, row in market_frame.iterrows()}
            if anchor_date not in market or not isclose(float(market[anchor_date].Close), market_ref["price"], rel_tol=1e-10):
                market = {}
                market_error = "BENCHMARK_ANCHOR_REVISED"
        except Exception:
            market_error = "BENCHMARK_LABEL_UNAVAILABLE"
    else:
        market_error = "BENCHMARK_REFERENCE_UNAVAILABLE"
    outcomes = []
    for h in policy.horizons:
        base = ForwardOutcome(**defaults, horizon=h.name, sessions=h.sessions)
        needed = dates[:h.sessions]
        if len(needed) < h.sessions:
            outcomes.append(replace(base, reason="HORIZON_NOT_MATURE"))
            continue
        if any(day not in by_date for day in needed):
            outcomes.append(replace(base, reason="MISSING_FORWARD_SESSION"))
            continue
        rows = [by_date[d] for d in needed]
        closes = [float(r.Close) for r in rows]
        price = ref["price"]
        forward = closes[-1] / price - 1
        benchmark_return = (float(market[needed[-1]].Close) / market_ref["price"] - 1
            if market_ref and needed[-1] in market else None)
        excess = forward - benchmark_return if benchmark_return is not None else None
        classification = realized_class(forward, h.threshold)
        hit = classification == "UPSIDE"
        if policy.winner_requires_nonnegative_excess:
            hit = (hit and excess >= 0) if excess is not None else None
        peak, drawdown = price, 0.
        for close in closes:
            peak = max(peak, close)
            drawdown = min(drawdown, close / peak - 1)
        crossing = next((i for i, close in enumerate(closes, 1) if close / price - 1 >= h.threshold), None)
        availability = max(utc(r.available_at) for r in rows)
        if benchmark_return is not None:
            availability = max(availability, utc(market[needed[-1]].available_at))
        outcomes.append(replace(base, status="AVAILABLE", reason=market_error if benchmark_return is None else None,
            end_at=utc(rows[-1].bar_close_at), label_available_at=availability,
            forward_return=forward, benchmark_forward_return=benchmark_return, excess_return=excess,
            mfe=max(0., max(float(r.High) / price - 1 for r in rows)),
            mae=min(0., min(float(r.Low) / price - 1 for r in rows)), max_drawdown=drawdown,
            realized_class=classification, hit=hit, time_to_threshold=crossing,
            threshold_at=utc(rows[crossing - 1].bar_close_at) if crossing else None,
            source_versions_json=canonical({"stock": {"source": archive.source, "version": archive.version,
                "content_hash": archive.content_hash}, "benchmark": {"source": market_archive.source,
                "version": market_archive.version, "content_hash": market_archive.content_hash} if market_archive else None})))
    return tuple(outcomes)
