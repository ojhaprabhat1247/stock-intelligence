"""Bounded daily technical evidence with distinct discovery and execution policies."""
from math import isfinite
from dataclasses import replace
from hashlib import sha256
import json
import pandas as pd
from app.indicators.technical import add_basic_indicators
from app.analysis.risk_engine import calculate_position_size
from app.technical_v2.bars import BarContract, eligible_bars, timestamp
from app.technical_v2.models import Evidence, Family, aggregate, ENGINE_VERSION, POLICY_VERSION
from app.technical_v2.structure import pivots, zones, base, participation
from app.technical_v2.lifecycle import SetupLifecycle
from app.technical_v2.context import relative_strength, absolute_context, weekly_context


def finite(value, default=None):
    return float(value) if value is not None and isfinite(float(value)) else default


def analyze(symbol, stock, market, sector, contract, checkpoint=None):
    data=eligible_bars(stock,contract)
    if len(data)<6:
        raise ValueError("At least six completed price bars required")
    indicators=add_basic_indicators(data)
    latest=indicators.iloc[-1]
    atr=finite(latest.ATR14)
    close=float(latest.Close)
    family_items=[]
    def evidence(family,state,score,quality=50.,confidence=100.,coverage=100.,metrics=None,owners=(),refs=(),reasons=()):
        item=Evidence(family,state,score,quality,confidence,coverage,contract.interval,
            timestamp(contract.evaluation_time).isoformat(),data.available_at.max().isoformat(),
            (data.bar_close_at.iloc[0].isoformat(),data.bar_close_at.iloc[-1].isoformat()),
            reasons,metrics or {},owners,refs,dict(provider=contract.provider,
                availability_basis=data.attrs["availability_basis"],convention=contract.convention))
        family_items.append(item)

    points=pivots(data)
    highs=[p for p in points if p["kind"]=="RESISTANCE"]
    lows=[p for p in points if p["kind"]=="SUPPORT"]
    ema20,ema50,ema200=(float(latest[x]) for x in ("EMA20","EMA50","EMA200"))
    slope=float(indicators.EMA20.iloc[-1]-indicators.EMA20.iloc[-6])
    trend="UPTREND" if close>ema20>ema50 and slope>0 else "DOWNTREND" if close<ema20<ema50 and slope<0 else "TRANSITION"
    hh=hl=None
    if len(highs)>=2 and len(lows)>=2 and atr:
        hh=highs[-1]["price"]-highs[-2]["price"]
        hl=lows[-1]["price"]-lows[-2]["price"]
        if abs(hh)<=.25*atr and abs(hl)<=.25*atr:
            trend="RANGE"
    trend_score={"UPTREND":80.,"DOWNTREND":20.,"TRANSITION":50.,"RANGE":50.}[trend]
    evidence(Family.TREND_STRUCTURE,trend,trend_score,quality=80. if hh is not None else 50.,
        confidence=min(100.,len(data)/50*100),coverage=min(100.,len(data)/50*100),
        metrics=dict(ema20=ema20,ema50=ema50,ema200=ema200,ema20_slope_5=slope,pivots=points,
            ema50_slope_5=float(indicators.EMA50.iloc[-1]-indicators.EMA50.iloc[-6]),
            ema200_slope_5=float(indicators.EMA200.iloc[-1]-indicators.EMA200.iloc[-6]),
            ema200_mature=len(data)>=200,higher_high=hh,higher_low=hl),owners=("ema_alignment","confirmed_pivots"),
        reasons=("Pivots optional for discovery; confirmed pivots required for structural execution",))

    rsi=finite(latest.RSI14); histogram=finite(latest.MACDHistogram)
    delta=finite(latest.MACDHistogram-indicators.MACDHistogram.iloc[-4])
    adx=finite(latest.ADX14)
    momentum=50.
    if rsi is not None and histogram is not None:
        direction=1 if histogram>0 and rsi>=50 else -1 if histogram<0 and rsi<=50 else 0
        momentum=50+direction*(20+10*(adx is not None and adx>=25))
        state="STRENGTHENING" if delta>0 else "WEAKENING" if delta<0 else "FLAT"
        confidence=min(100.,len(data)/35*100)
        evidence(Family.MOMENTUM_ACCELERATION,state,momentum,confidence=confidence,coverage=confidence,
            metrics=dict(rsi=rsi,macd=finite(latest.MACD),signal=finite(latest.MACDSignal),histogram=histogram,
                histogram_change_3=delta,adx=adx,plus_di=finite(latest.PlusDI14),minus_di=finite(latest.MinusDI14)),
            owners=("momentum_oscillators","directional_movement"))
    else:
        evidence(Family.MOMENTUM_ACCELERATION,"UNAVAILABLE",None,confidence=0.,coverage=0.)
    part=participation(data)
    evidence(Family.VOLUME_PARTICIPATION,part["state"],part["score"],
        confidence=part["confidence"],coverage=part["coverage"],metrics=part,owners=("volume_participation",))

    current_base=base(data,atr or 0)
    row_hashes={row.bar_close_at.isoformat():sha256(json.dumps(
        [finite(row[x]) for x in ("Open","High","Low","Close","Volume")],
        allow_nan=False).encode()).hexdigest() for _,row in data.iterrows()}
    lifecycle=SetupLifecycle(symbol,contract.interval)
    if checkpoint is not None:
        if checkpoint.get("policy_version")!=POLICY_VERSION:
            raise ValueError("Checkpoint policy mismatch; replay required")
        lifecycle=SetupLifecycle.restore(checkpoint["lifecycle"])
        if lifecycle.symbol!=symbol or lifecycle.interval!=contract.interval:
            raise ValueError("Checkpoint identity mismatch")
        if lifecycle.last_bar and timestamp(lifecycle.last_bar)>timestamp(contract.evaluation_time):
            raise ValueError("Checkpoint contains future evidence")
        if lifecycle.knowledge_at and timestamp(lifecycle.knowledge_at)>timestamp(contract.evaluation_time):
            raise ValueError("Checkpoint was not available at evaluation")
        for at,value in row_hashes.items():
            old=checkpoint["row_hashes"].get(at)
            if old is not None and old!=value:
                raise ValueError("Historical revision detected; replay from prior snapshot required")
        new_positions=[i for i,at in enumerate(data.bar_close_at)
            if lifecycle.last_bar and at.isoformat()>lifecycle.last_bar]
        if new_positions and new_positions[0]<20:
            raise ValueError("Checkpoint continuation requires 20 preceding bars; supply adequate history")
    for i in range(20,len(data)):
        if lifecycle.last_bar and data.bar_close_at.iloc[i].isoformat()<=lifecycle.last_bar:
            continue
        historical=indicators.iloc[:i]
        prior_atr=finite(historical.ATR14.iloc[-1])
        if not prior_atr or prior_atr<=0:
            continue
        row=data.iloc[i]
        lifecycle.step(dict(at=row.bar_close_at.isoformat(),available_at=data.available_at.iloc[:i+1].max().isoformat(),close=float(row.Close),
            high=float(row.High),low=float(row.Low)),base(historical,prior_atr),
            prior_atr,participation(data.iloc[:i+1]))
    breakout=lifecycle.output()
    state=breakout["state"]
    if state in {"FAILED_BREAKOUT", "BREAKDOWN"}:
        current_base = {**current_base, "state":"BASE_INVALIDATED", "reason":state}
    state_score={"BREAKOUT_CONFIRMED":85.,"CONTINUATION":80.,"RETEST":75.,
        "BREAKOUT_APPROACHING":60.,"BREAKOUT_ATTEMPT":55.,"BASE_FORMING":50.,
        "FAILED_BREAKOUT":20.,"BREAKDOWN":15.,"EXTENDED":50.,"NO_SETUP":50.}
    # Confirmation participation is a prerequisite/reference, not another score increment.
    evidence(Family.BREAKOUT_BASE,state,state_score[state],confidence=100. if len(data)>=20 else 0.,
        coverage=100. if len(data)>=20 else 0.,metrics=dict(base=current_base,lifecycle=breakout),
        owners=("base_geometry","level_crossing"),refs=("volume_participation","confirmed_pivots"))
    zone_list=zones(data,atr or 0)
    for zone in zone_list:
        distance=zone["low"]-close if close<zone["low"] else zone["high"]-close if close>zone["high"] else 0.
        zone.update(distance_price=distance,distance_atr=distance/atr if atr else None,
            distance_percent=100*distance/close)
    support=sorted([z for z in zone_list if z["kind"]=="SUPPORT" and not z["invalidated"] and z["low"]<close],key=lambda z:z["high"],reverse=True)
    resistance=sorted([z for z in zone_list if z["kind"]=="RESISTANCE" and not z["invalidated"] and z["high"]>close],key=lambda z:z["low"])
    if atr:
        prior=finite(indicators.ATR14.iloc[-11]) if len(data)>24 else None
        contraction=atr/prior if prior and prior>0 else None
        volstate="CONTRACTING" if contraction is not None and contraction<.8 else "EXPANDING" if contraction is not None and contraction>1.2 else "NORMAL"
        evidence(Family.VOLATILITY_COMPRESSION,volstate,50.,metrics=dict(atr=atr,atr_percent=100*atr/close,
            contraction=contraction,ema_extension_atr=(close-ema20)/atr),owners=("volatility",))
    else:
        evidence(Family.VOLATILITY_COMPRESSION,"UNAVAILABLE",None,confidence=0.,coverage=0.)

    benchmark_errors={}
    def optional(frame,name):
        if frame is None or frame.empty:
            benchmark_errors[name]="UNAVAILABLE"; return None
        try:
            return eligible_bars(frame,replace(contract,provider=frame.attrs.get("provider",contract.provider)))
        except ValueError as error:
            benchmark_errors[name]=str(error); return None
    market_bars=optional(market,"market"); sector_bars=optional(sector,"sector")
    market_rs=relative_strength(data,market_bars) if contract.interval=="1d" else {"periods":{},"acceleration":"UNAVAILABLE"}
    sector_rs=relative_strength(data,sector_bars) if contract.interval=="1d" else {"periods":{},"acceleration":"UNAVAILABLE"}
    evidence(Family.RELATIVE_STRENGTH_LEADERSHIP,"DERIVED" if contract.interval=="1d" else "UNAVAILABLE",None,
        confidence=0.,coverage=0.,metrics=dict(market=market_rs,sector=sector_rs),owners=("relative_returns",),
        reasons=("Directional ownership belongs exclusively to MARKET_RS and SECTOR_RS channels",))
    context=dict(market=absolute_context(market_bars),sector=absolute_context(sector_bars),
        sector_vs_market=relative_strength(sector_bars,market_bars) if sector_bars is not None and contract.interval=="1d" else {},
        benchmark_errors=benchmark_errors)
    evidence(Family.MARKET_SECTOR_CONTEXT,"CONTEXT_ONLY",None,confidence=0.,coverage=0.,metrics=context,
        owners=("benchmark_absolute_trend",),reasons=("Context constrains execution; no duplicate relative-return vote",))
    weekly=weekly_context(data,contract.evaluation_time,contract.exchange) if contract.interval=="1d" else dict(state="UNAVAILABLE",confidence=0.)
    evidence(Family.EXECUTION_RISK,"GATE_ONLY",None,confidence=0.,coverage=0.,owners=("execution_constraints",))
    score=aggregate(family_items)
    # Missing/conflicting higher-timeframe context affects reliability, not direction.
    weekly_factor=.8+.2*weekly["confidence"]/100
    score["confidence"]*=weekly_factor
    score["coverage"]*=weekly_factor
    bias="BULLISH" if score["score"]>=55 else "BEARISH" if score["score"]<=45 else "NEUTRAL"
    setup_quality = (90. if state in {"BREAKOUT_CONFIRMED","RETEST","CONTINUATION"} and trend=="UPTREND"
        else 70. if (trend=="UPTREND" and momentum>50) or (trend=="DOWNTREND" and momentum<50)
        else 40.)
    quality="STRONG" if setup_quality>=80 else "MODERATE" if setup_quality>=60 else "WEAK"
    score["quality"] = setup_quality
    rs_values=[p["relative_return"] for rs in (market_rs,sector_rs) for p in rs["periods"].values()]
    rs_positive=sum(v>0 for v in rs_values)
    discovery_score=25*(trend=="UPTREND")+20*(market_rs.get("rs_trend") is not None and market_rs["rs_trend"]>0)
    discovery_score+=20*(current_base["state"] in {"BASE_FORMING","BASE_MATURE","TIGHTENING"})
    discovery_score+=20*(rs_positive/6)+15*(part.get("rvol",0)>=1 and momentum>=50)
    discovery_state="EMERGING_LEADER" if discovery_score>=65 else "HIGH_POTENTIAL" if discovery_score>=40 else "WATCH" if trend!="DOWNTREND" else "LOW_PRIORITY"
    gap=100*(float(data.Open.iloc[-1])/float(data.Close.iloc[-2])-1)
    return dict(engine_version=ENGINE_VERSION,policy_version=POLICY_VERSION,interval=contract.interval,
        as_of=data.attrs["as_of"],available_at=data.available_at.max().isoformat(),
        provenance=dict(data.attrs),families={e.family.value:e.as_dict() for e in family_items},
        technical_score=score,technical=dict(bias=bias,quality=quality,trend=trend,rsi=rsi),
        discovery=dict(state=discovery_state,score=discovery_score,retained=discovery_state!="LOW_PRIORITY",
            confidence=.6*score["confidence"]+.4*(100*len(rs_values)/6),
            coverage=.6*score["coverage"]+.4*(100*len(rs_values)/6),execution_independent=True),
        market_rs=market_rs,sector_rs=sector_rs,weekly=weekly,context=context,
        zones=dict(all=zone_list,nearest_support=support[0] if support else None,
            nearest_resistance=resistance[0] if resistance else None),
        lifecycle=breakout,lifecycle_checkpoint=dict(policy_version=POLICY_VERSION,
            lifecycle=lifecycle.snapshot(),row_hashes={**(checkpoint["row_hashes"] if checkpoint else {}),**row_hashes}),
        atr=atr,last_close=close,ema20=ema20,gap_percent=gap,
        gap_context=dict(state="GAP_UP" if gap>0 else "GAP_DOWN" if gap<0 else "FLAT",
            percent=gap,previous_completed_at=data.bar_close_at.iloc[-2].isoformat(),
            prior_close=float(data.Close.iloc[-2]),current_open=float(data.Open.iloc[-1]),
            scope="DAILY_SESSION" if contract.interval=="1d" else "BAR_GAP_ONLY"),
        missing_evidence=([e.family.value for e in family_items if e.state=="UNAVAILABLE"]
            + (["WEEKLY_CONTEXT"] if weekly["state"]=="UNAVAILABLE" else [])
            + (["MARKET_RS"] if not market_rs["periods"] else [])
            + (["SECTOR_RS"] if not sector_rs["periods"] else [])),
        intraday_strategy="NOT_IMPLEMENTED" if contract.interval!="1d" else "NOT_APPLICABLE")


def trade_plan(result,reference,capital,risk_percent):
    for value in (reference,capital,risk_percent):
        if not isfinite(value) or value<=0:
            raise ValueError("Invalid trade inputs")
    atr=result["atr"]; lifecycle=result["lifecycle"]; setup=lifecycle["setup"]
    state=lifecycle["state"]
    plan=dict(status="WAIT_FOR_STRUCTURE",reason="NO_EXECUTABLE_SETUP",entry_price=reference,
        stop_price=None,target1=None,target2=None,target3=None,quantity=0,actual_risk=0.,
        rr1=None,stop_percent=None,requires_live_revalidation=True,
        target3_status="UNAVAILABLE",target_methods={},execution_state="NO_VALID_SETUP")
    if result["interval"]!="1d":
        return plan|dict(reason="INTRADAY_STRATEGY_NOT_IMPLEMENTED")
    if not atr or not setup:
        return plan
    volume=result["families"]["VOLUME_PARTICIPATION"]["metrics"]
    level=setup["boundary"]
    zone=(level-.25*atr,level+.75*atr)
    plan.update(entry_zone=zone,breakout_level=level,setup_id=setup["setup_id"],
        setup_expiry=dict(created_at=setup["created_at"],completed_bar_limit=setup["expires_after_bars"],
            elapsed=setup["bars_elapsed"]))
    if state in {"EXTENDED","FAILED_BREAKOUT","BREAKDOWN"} or reference-level>3*atr:
        return plan|dict(reason=state if state in {"FAILED_BREAKOUT","BREAKDOWN"} else "EXTENDED_DO_NOT_CHASE",execution_state="WAIT_FOR_PULLBACK" if state not in {"FAILED_BREAKOUT","BREAKDOWN"} else "AVOID")
    if volume.get("current_volume",0)<=0 or volume.get("confidence",0)<75:
        return plan|dict(reason="UNRELIABLE_EXECUTION_VOLUME",execution_state="WATCH")
    if state not in {"BREAKOUT_CONFIRMED","RETEST","CONTINUATION"}:
        return plan|dict(execution_state="WAIT_FOR_BREAKOUT",reason="COMPLETED_BREAKOUT_CONFIRMATION_REQUIRED")
    if reference < level-.25*atr or reference>zone[1]:
        return plan|dict(execution_state="WAIT_FOR_PULLBACK",reason="REFERENCE_OUTSIDE_ENTRY_ZONE")
    entry=max(reference,zone[1])
    support=result["zones"]["nearest_support"]
    anchor=support["low"] if support and support["low"]<entry else setup["support"]
    stop=anchor-.25*atr
    if stop<=0 or stop>=entry:
        return plan
    distance=entry-stop; percent=distance/entry*100
    if percent>8:
        return plan|dict(reason="REJECT_TOO_WIDE")
    pos=calculate_position_size(capital,risk_percent,entry,stop)
    if pos["quantity"]<=0:
        return plan|dict(reason="ZERO_POSITION_SIZE")
    target1=entry+2*distance; target2=entry+3*distance
    resistance=result["zones"]["nearest_resistance"]
    if resistance and entry<resistance["low"]<target1:
        return plan|dict(reason="INSUFFICIENT_STRUCTURAL_ROOM",execution_state="WAIT_FOR_BREAKOUT")
    if result["weekly"]["state"]=="CONFLICTING" or result["context"]["market"]["state"]=="DOWNTREND" or result["context"]["sector"]["state"]=="DOWNTREND":
        return plan|dict(reason="ADVERSE_MARKET_OR_HIGHER_TIMEFRAME_CONTEXT",execution_state="WATCH")
    return plan|dict(status="VALID",reason=None,entry_price=entry,conservative_sizing_entry=entry,
        stop_price=stop,structural_invalidation=anchor,target1=target1,target2=target2,
        target_methods={"target1":"R_MULTIPLE","target2":"R_MULTIPLE"},
        target_caveat="Risk projections do not establish resistance-free upside",
        quantity=pos["quantity"],position_value=pos["position_value"],actual_risk=pos["actual_risk"],
        rr1=2.,stop_percent=percent,execution_state="QUALIFIED")
