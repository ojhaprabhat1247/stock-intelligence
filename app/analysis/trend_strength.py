import pandas as pd


def analyze_trend_strength(
    data: pd.DataFrame
) -> dict:

    if data.empty:
        raise ValueError(
            "Cannot analyze empty market data."
        )

    required_columns = [
        "ADX14",
        "PlusDI14",
        "MinusDI14"
    ]

    missing = [
        column
        for column in required_columns
        if column not in data.columns
    ]

    if missing:
        raise ValueError(
            f"Missing trend strength columns: {missing}"
        )

    latest = data.iloc[-1]

    adx = float(latest["ADX14"])
    plus_di = float(latest["PlusDI14"])
    minus_di = float(latest["MinusDI14"])

    if pd.isna([adx, plus_di, minus_di]).any():
        raise ValueError(
            "Invalid ADX/DI values."
        )

    if plus_di > minus_di:
        direction = "BULLISH"

    elif minus_di > plus_di:
        direction = "BEARISH"

    else:
        direction = "NEUTRAL"

    if adx < 20:
        strength = "WEAK"

    elif adx < 25:
        strength = "MODERATE"

    elif adx < 40:
        strength = "STRONG"

    else:
        strength = "VERY_STRONG"

    return {
        "direction": direction,
        "strength": strength,
        "adx": adx,
        "plus_di": plus_di,
        "minus_di": minus_di
    }