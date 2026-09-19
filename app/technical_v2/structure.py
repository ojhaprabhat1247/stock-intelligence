"""Trailing structure and zones; all levels retain confirmation times."""
from math import isfinite


def pivots(data, window=3):
    result = []
    for i in range(window, len(data) - window):
        for col, kind in (("High", "RESISTANCE"), ("Low", "SUPPORT")):
            value = float(data[col].iloc[i])
            neighbors = list(data[col].iloc[i-window:i]) + list(data[col].iloc[i+1:i+window+1])
            valid = value > max(neighbors) if kind == "RESISTANCE" else value < min(neighbors)
            if valid:
                result.append(dict(kind=kind, price=value, index=i,
                    pivot_at=data.bar_close_at.iloc[i].isoformat(),
                    confirmed_bar_at=data.bar_close_at.iloc[i+window].isoformat(),
                    confirmed_at=data.available_at.iloc[i-window:i+window+1].max().isoformat()))
    return result


def zones(data, atr, window=3):
    if not isfinite(atr) or atr <= 0:
        return []
    points = pivots(data, window)
    result = []
    # Sorted deterministic bounded-span clusters, not transitive chains.
    for kind in ("SUPPORT", "RESISTANCE"):
        clusters = []
        for p in sorted((p for p in points if p["kind"] == kind), key=lambda p:(p["price"],p["pivot_at"])):
            if not clusters or p["price"] - clusters[-1][0]["price"] > .5 * atr:
                clusters.append([p])
            else:
                clusters[-1].append(p)
        for group in clusters:
            low = min(p["price"] for p in group) - .125 * atr
            high = max(p["price"] for p in group) + .125 * atr
            confirmed = max(p["confirmed_at"] for p in group)
            confirmed_bar = max(p["confirmed_bar_at"] for p in group)
            later = data.loc[data.bar_close_at.map(lambda x:x.isoformat()) > confirmed_bar]
            invalid = bool((later.Close < low - .25*atr).any()) if kind == "SUPPORT" else bool((later.Close > high + .25*atr).any())
            age = len(data) - 1 - max(p["index"] for p in group)
            result.append(dict(kind=kind, low=low, high=high, touches=len(group),
                strength=min(100, len(group)*25) * max(.25, 1-age/252),
                confirmed_at=confirmed, source_pivots=group, invalidated=invalid))
    return sorted(result, key=lambda z:(z["kind"], z["low"]))


def base(data, atr, lookback=20):
    if len(data) < lookback or not isfinite(atr) or atr <= 0:
        return dict(state="NO_BASE", reason="INSUFFICIENT_HISTORY")
    recent = data.iloc[-lookback:]
    high, low = float(recent.High.max()), float(recent.Low.min())
    width = high-low
    ranges = recent.High-recent.Low
    prior = float(ranges.iloc[:lookback//2].mean())
    contraction = float(ranges.iloc[lookback//2:].mean()) / prior if prior > 0 else 1
    displacement = abs(float(recent.Close.iloc[-1]-recent.Close.iloc[0]))
    # A directional run is not a base even when its absolute range is narrow.
    is_base = width <= 8*atr and displacement <= .65*width
    touches = sum(float(v) >= high-.5*atr for v in recent.High)
    # Count separated visits, not a run of adjacent bars as many confirmations.
    visits = sum(recent.High.iloc[i] >= high-.5*atr and
        (i == 0 or recent.High.iloc[i-1] < high-.5*atr) for i in range(len(recent)))
    state = "NO_BASE"
    if is_base:
        state = "BASE_FORMING"
        if visits >= 2:
            state = "BASE_MATURE"
        if contraction <= .75 and visits >= 2:
            state = "TIGHTENING"
    return dict(state=state, high=high, low=low, width=width, normalized_width=width/atr,
        width_percent=100*width/float(recent.Close.iloc[-1]), duration=lookback,
        contraction=contraction, resistance_visits=int(visits), resistance_touches=int(touches),
        support_stability=float(recent.Low.iloc[-10:].min()-recent.Low.iloc[:10].min())/atr,
        location=(float(recent.Close.iloc[-1])-low)/width if width else .5,
        entering_trend=(float(data.Close.iloc[-lookback])-float(data.Close.iloc[-lookback-5]))/atr if len(data)>lookback+5 else None,
        start_at=recent.bar_close_at.iloc[0].isoformat(), end_at=recent.bar_close_at.iloc[-1].isoformat(),
        confirmed_at=recent.available_at.max().isoformat())


def participation(data):
    if len(data) < 6:
        return dict(state="UNAVAILABLE", score=None, confidence=0., coverage=0.)
    baseline = data.Volume.iloc[max(0,len(data)-21):-1]
    usable = baseline.notna() & (baseline > 0)
    current = float(data.Volume.iloc[-1])
    coverage = 100*float(usable.sum())/20
    mean = float(baseline[usable].mean()) if usable.any() else 0
    if not isfinite(current) or not mean or usable.sum() < 5:
        return dict(state="UNAVAILABLE", score=None, confidence=0., coverage=0.)
    ratio = current/mean
    confidence = min(100.,coverage)
    if ratio > 100:
        return dict(state="UNRELIABLE", score=None, confidence=0., coverage=0., rvol=ratio)
    delta = float(data.Close.iloc[-1]-data.Close.iloc[-2])
    direction = 1 if delta > 0 else -1 if delta < 0 else 0
    strength = min(35., max(0.,ratio-1)*25)
    score = 50 + direction*strength
    if current == 0:
        confidence *= .25
    previous_recent = data.Volume.iloc[-6:-1].mean()
    acceleration = float(previous_recent/mean) if isfinite(previous_recent) else None
    prior_block=data.Volume.iloc[-20:-10].mean() if len(data)>=20 else float("nan")
    recent_block=data.Volume.iloc[-10:].mean()
    contraction=float(recent_block/prior_block) if isfinite(prior_block) and prior_block>0 and isfinite(recent_block) else None
    return dict(state="NO_VOLUME" if current == 0 else "EXPANDING" if ratio >= 1.5 else "NORMAL",
        score=score, confidence=confidence, coverage=min(100.,coverage), rvol=ratio,
        baseline=mean, baseline_end=data.bar_close_at.iloc[-2].isoformat(),
        acceleration=acceleration,volume_contraction=contraction, turnover=float(data.Close.iloc[-1])*current,
        turnover_method="CLOSE_TIMES_VOLUME_PROXY", current_volume=current)
