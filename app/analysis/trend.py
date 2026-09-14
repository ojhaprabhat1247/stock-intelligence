import pandas as pd


def calculate_ema_slope(
    data: pd.DataFrame,
    column: str,
    lookback: int = 5
) -> float:

    if len(data) <= lookback:
        raise ValueError(
            "Not enough data to calculate EMA slope."
        )

    current_ema = float(data[column].iloc[-1])
    previous_ema = float(data[column].iloc[-1 - lookback])

    if previous_ema == 0:
        raise ValueError(
            "Invalid previous EMA value."
        )

    slope_percent = (
        (current_ema - previous_ema)
        / previous_ema
    ) * 100

    return slope_percent

def classify_trend(
    data: pd.DataFrame
) -> dict:

    if data.empty:
        raise ValueError("Cannot analyze empty market data.")

    required_columns = [
        "Close",
        "EMA20",
        "EMA50",
        "EMA200"
    ]

    missing = [
        column
        for column in required_columns
        if column not in data.columns
    ]

    if missing:
        raise ValueError(
            f"Missing trend columns: {missing}"
        )

    latest = data.iloc[-1]

    close = float(latest["Close"])
    ema20 = float(latest["EMA20"])
    ema50 = float(latest["EMA50"])
    ema200 = float(latest["EMA200"])
    
    ema20_slope = calculate_ema_slope(
    data, "EMA20"
    )

    ema50_slope = calculate_ema_slope(
        data, "EMA50"
    )

    ema200_slope = calculate_ema_slope(
        data, "EMA200"
    )

    if pd.isna([close, ema20, ema50, ema200]).any():
        raise ValueError(
            "Trend indicators contain invalid values."
        )

    if close > ema20 > ema50 > ema200:
        trend = "STRONG_BULLISH"

    elif close > ema20 and ema20 > ema50:
        trend = "BULLISH"

    elif close < ema20 < ema50 < ema200:
        trend = "STRONG_BEARISH"

    elif close < ema20 and ema20 < ema50:
        trend = "BEARISH"

    else:
        trend = "SIDEWAYS"
    
    
    
    if (
    ema20_slope > 0
    and ema50_slope > 0
    and ema200_slope > 0
    ):
        slope_alignment = "RISING"

    elif (
        ema20_slope < 0
        and ema50_slope < 0
        and ema200_slope < 0
    ):
        slope_alignment = "FALLING"

    else:
        slope_alignment = "MIXED"
        
        
    return {
    "trend": trend,
    "close": close,
    "ema20": ema20,
    "ema50": ema50,
    "ema200": ema200,
    "ema20_slope": ema20_slope,
    "ema50_slope": ema50_slope,
    "ema200_slope": ema200_slope,
    "slope_alignment": slope_alignment
}