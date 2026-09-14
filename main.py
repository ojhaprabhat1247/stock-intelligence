from app.data.market_data import get_stock_data
from app.indicators.technical import add_basic_indicators
from app.data.market_clock import (
    get_india_time,
    get_market_session,
    validate_daily_data_freshness
)

def main():
    print("\n==============================")
    print("     STOCK INTELLIGENCE")
    print("==============================")
    
    
    current_time = get_india_time()
    market_session = get_market_session(current_time)

    print(f"India Time : {current_time.strftime('%Y-%m-%d %H:%M:%S')}")
    print(f"Market     : {market_session}")
    
    symbol = input("Enter stock symbol: ").strip().upper()
    exchange = input("Enter exchange (NSE/BSE): ").strip().upper()

    try:
        data = get_stock_data(
            symbol=symbol,
            exchange=exchange,
            period="1y",
            interval="1d"
        )
        validate_daily_data_freshness(
            data.index[-1],
            exchange,
            current_time
        )
        
        data = add_basic_indicators(data)
        latest = data.iloc[-1]

        print("\n==============================")
        print("Latest Market Data")
        print("==============================")

        print(f"Symbol   : {symbol}")
        print(f"Exchange : {exchange}")
        print(f"Date     : {data.index[-1]}")
        print(f"Open     : ₹{latest['Open']:.2f}")
        print(f"High     : ₹{latest['High']:.2f}")
        print(f"Low      : ₹{latest['Low']:.2f}")
        print(f"Close    : ₹{latest['Close']:.2f}")
        print(f"Volume   : {latest['Volume']:,.0f}")
        print(f"Rows     : {len(data)}")
        
        print(f"EMA 20   : ₹{latest['EMA20']:.2f}")
        print(f"EMA 50   : ₹{latest['EMA50']:.2f}")
        print(f"EMA 200  : ₹{latest['EMA200']:.2f}")
        print(f"RSI 14   : {latest['RSI14']:.2f}")
        print(f"ATR 14   : ₹{latest['ATR14']:.2f}")
        print(f"Vol Avg20: {latest['VolumeAvg20']:,.0f}")
        print(f"Vol Ratio: {latest['VolumeRatio']:.2f}x")

    except Exception as error:
        print("\nERROR:")
        print(error)


if __name__ == "__main__":
    main()