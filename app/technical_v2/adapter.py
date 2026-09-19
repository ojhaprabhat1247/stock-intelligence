from app.technical_v2.bars import BarContract, timestamp
from app.technical_v2.engine import analyze, trade_plan


def build_record(symbol,stock,market,sector,capital,risk_percent,session,live_price,options,sources=None,timestamps=None):
    symbol=symbol.strip().upper()
    if not symbol:
        raise ValueError("Symbol required")
    contract=BarContract(**options["bar_contract"])
    result=analyze(symbol,stock,market,sector,contract,options.get("checkpoint"))
    if session in {"OPEN","SPECIAL_OPEN"}:
        quote_at=options.get("live_quote_at")
        cutoff=timestamp(contract.evaluation_time)
        if live_price is None or quote_at is None or not options.get("live_quote_verified"):
            raise ValueError("Verified fresh live quote required")
        age=(cutoff-timestamp(quote_at)).total_seconds()
        if age<0 or age>30:
            raise ValueError("Stale/future required live quote")
    reference=live_price if session in {"OPEN","SPECIAL_OPEN"} else result["last_close"]
    plan=trade_plan(result,float(reference),capital,risk_percent)
    technical=result["technical"]
    legacy="QUALIFIED" if plan["status"]=="VALID" and technical["bias"]=="BULLISH" else "WATCHLIST"
    if technical["bias"]=="BEARISH" or plan["execution_state"]=="AVOID":
        legacy="REJECT"
    return dict(symbol=symbol,technical_v2=result,technical=technical,
        technical_bias=technical["bias"],technical_quality=technical["quality"],
        market_rs=result["market_rs"],sector_rs=result["sector_rs"],
        leader=dict(score=result["discovery"]["score"],classification=result["discovery"]["state"]),
        leader_score=result["discovery"]["score"],leader_classification=result["discovery"]["state"],
        discovery=result["discovery"],trade_plan=plan,decision=legacy,reason=plan["reason"],
        ranking_score=result["discovery"]["score"],ranking_classification=result["discovery"]["state"],
        opportunity_state="WATCHLIST",entry_price=plan["entry_price"],stop_price=plan["stop_price"],
        target1=plan["target1"],target2=plan["target2"],quantity=plan["quantity"],actual_risk=plan["actual_risk"],
        rr1=plan["rr1"],stop_percent=plan["stop_percent"],reference_price=reference,
        reference_price_source="LIVE_PRICE" if session in {"OPEN","SPECIAL_OPEN"} else "LAST_CLOSE",
        market_session=session,last_close=result["last_close"],live_price=live_price,
        data_sources=sources or {},data_timestamps=timestamps or {},
        execution_policy="SWING_V2",legacy_decision=legacy)
