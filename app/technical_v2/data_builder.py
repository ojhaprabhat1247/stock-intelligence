"""V2 acquisition adapter: optional benchmarks never truncate stock history."""
from datetime import datetime
from zoneinfo import ZoneInfo
from app.data.symbol_universe import get_stock_config
from app.data.market_data import build_ticker
from app.data.market_clock import get_market_session
from app.data.data_errors import LivePriceRequiredError
from app.technical_v2.bars import timestamp


def build_input(symbol,period,interval,current_time,provider,providers,benchmark_cache, *,
                stock_config=None, before_request=None, provider_instances=None):
    # Import at call time to preserve provider injection and avoid new provider architecture.
    from app.data.scan_data_builder import _resolve_provider_chain, _get_routed_benchmark
    from app.data.provider_router import route_market_data, route_live_price
    config=dict(stock_config) if stock_config is not None else get_stock_config(symbol)
    if config["symbol"] != symbol.strip().upper() or config["exchange"] not in {"NSE", "BSE"}:
        raise ValueError("Invalid supplied stock configuration")
    exchange=config["exchange"]
    cutoff=current_time or datetime.now(ZoneInfo("Asia/Kolkata"))
    chain=_resolve_provider_chain(provider,providers)
    ticker=build_ticker(config["symbol"],exchange)
    stock=route_market_data(ticker,exchange,chain,period,interval,cutoff,
        **({"provider_instances":provider_instances} if provider_instances is not None else {}),
        **({"before_request":before_request} if before_request is not None else {}))
    optional={}; errors={}
    for name in ("market","sector"):
        if not config.get(name+"_benchmark"):
            optional[name]=None; errors[name]="BENCHMARK_NOT_MAPPED"
            continue
        try:
            optional[name]=_get_routed_benchmark(config[name+"_benchmark"],exchange,chain,
                period,interval,cutoff,benchmark_cache,
                **({"before_request":before_request} if before_request else {}),
                **({"provider_instances":provider_instances} if provider_instances is not None else {}))
        except (ValueError,RuntimeError) as error:
            optional[name]=None; errors[name]=str(error)
    session=get_market_session(cutoff,exchange)
    quote=None
    if session in {"OPEN","SPECIAL_OPEN"}:
        if before_request:
            before_request()
        quote=route_live_price(ticker,exchange,chain,cutoff)
        if not quote.freshness_verified or quote.exchange_timestamp is None:
            raise LivePriceRequiredError("Verified fresh live quote required")
        age=(timestamp(cutoff)-timestamp(quote.exchange_timestamp)).total_seconds()
        if age<0 or age>30:
            raise LivePriceRequiredError("Required live quote stale/future")
    # Explicit supported provider conventions. Unknown sources must declare semantics.
    if stock.provider not in {"YAHOO","ANGEL_ONE"}:
        raise ValueError("V2 requires declared provider timestamp semantics")
    result=dict(symbol=config["symbol"],exchange=exchange,sector=config["sector"],
        market_session=session,stock_data=stock.data.copy(),stock_provider=stock.provider,
        stock_latest_timestamp=stock.latest_timestamp,stock_fetched_at=stock.fetched_at,
        live_price=quote.price if quote else None,live_price_provider=quote.provider if quote else None,
        live_price_fetched_at=quote.fetched_at if quote else None,benchmark_errors=errors,
        technical_options=dict(bar_contract=dict(interval=interval,evaluation_time=cutoff,
            convention="SESSION_DATE" if interval=="1d" else "START",mode="LIVE",
            exchange=exchange,provider=stock.provider,calendar_policy="CONSERVATIVE_PAST_DAILY"),live_quote_verified=bool(quote),
            live_quote_at=quote.exchange_timestamp if quote else None))
    for name,routed in optional.items():
        result[name+"_data"]=routed.data.copy() if routed else None
        result[name+"_provider"]=routed.provider if routed else None
        result[name+"_latest_timestamp"]=routed.latest_timestamp if routed else None
        result[name+"_fetched_at"]=routed.fetched_at if routed else None
    return result
