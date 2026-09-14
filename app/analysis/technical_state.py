import pandas as pd

from app.analysis.trend import classify_trend
from app.analysis.market_structure import classify_market_structure
from app.analysis.trend_strength import analyze_trend_strength


def analyze_technical_state(
    data: pd.DataFrame
) -> dict:

    if data.empty:
        raise ValueError(
            "Cannot analyze empty market data."
        )

    required_columns = [
        "Close",
        "EMA20",
        "EMA50",
        "EMA200",
        "RSI14",
        "MACD",
        "MACDSignal",
        "MACDHistogram",
        "ATR14",
        "ADX14",
        "PlusDI14",
        "MinusDI14",
    ]

    missing = [
        column
        for column in required_columns
        if column not in data.columns
    ]

    if missing:
        raise ValueError(
            f"Missing technical state columns: {missing}"
        )

    trend_result = classify_trend(data)
    structure_result = classify_market_structure(data)
    strength_result = analyze_trend_strength(data)

    latest = data.iloc[-1]

    rsi = float(latest["RSI14"])
    macd = float(latest["MACD"])
    macd_signal = float(latest["MACDSignal"])
    macd_histogram = float(latest["MACDHistogram"])

    if pd.isna([
        rsi,
        macd,
        macd_signal,
        macd_histogram
    ]).any():
        raise ValueError(
            "Invalid momentum indicator values."
        )

    # -------------------------
    # Momentum interpretation
    # -------------------------

    if (
        macd > macd_signal
        and macd_histogram > 0
    ):
        macd_direction = "BULLISH"

    elif (
        macd < macd_signal
        and macd_histogram < 0
    ):
        macd_direction = "BEARISH"

    else:
        macd_direction = "NEUTRAL"

    if rsi >= 60:
        rsi_state = "BULLISH"
    elif rsi <= 40:
        rsi_state = "BEARISH"
    else:
        rsi_state = "NEUTRAL"

    # -------------------------
    # Directional evidence
    # -------------------------

    bullish_points = 0
    bearish_points = 0

    trend = trend_result["trend"]

    if trend in {
        "BULLISH",
        "STRONG_BULLISH"
    }:
        bullish_points += 2

    elif trend in {
        "BEARISH",
        "STRONG_BEARISH"
    }:
        bearish_points += 2

    structure = structure_result["structure"]

    if structure == "BULLISH":
        bullish_points += 2

    elif structure == "BEARISH":
        bearish_points += 2

    direction = strength_result["direction"]

    if direction == "BULLISH":
        bullish_points += 1

    elif direction == "BEARISH":
        bearish_points += 1

    if macd_direction == "BULLISH":
        bullish_points += 1

    elif macd_direction == "BEARISH":
        bearish_points += 1

    if rsi_state == "BULLISH":
        bullish_points += 1

    elif rsi_state == "BEARISH":
        bearish_points += 1

    # -------------------------
    # Final bias
    # -------------------------

    difference = bullish_points - bearish_points

    if difference >= 3:
        bias = "BULLISH"

    elif difference <= -3:
        bias = "BEARISH"

    else:
        bias = "NEUTRAL"

    # -------------------------
    # Trend quality
    # -------------------------

    confirmations = []

    # --------------------------------
    # EMA slope must agree with bias
    # --------------------------------

    slope_alignment = trend_result[
        "slope_alignment"
    ]

    if bias == "BULLISH":
        confirmations.append(
            slope_alignment == "RISING"
        )

    elif bias == "BEARISH":
        confirmations.append(
            slope_alignment == "FALLING"
        )

    else:
        confirmations.append(False)


    # --------------------------------
    # Market structure must agree
    # --------------------------------

    structure = structure_result[
        "structure"
    ]

    if bias == "BULLISH":
        confirmations.append(
            structure == "BULLISH"
        )

    elif bias == "BEARISH":
        confirmations.append(
            structure == "BEARISH"
        )

    else:
        confirmations.append(False)


    # --------------------------------
    # ADX direction + strength
    # must both agree
    # --------------------------------

    adx_direction = strength_result[
        "direction"
    ]

    adx_strength = strength_result[
        "strength"
    ]

    strong_adx = adx_strength in {
        "STRONG",
        "VERY_STRONG"
    }

    if bias == "BULLISH":
        confirmations.append(
            adx_direction == "BULLISH"
            and strong_adx
        )

    elif bias == "BEARISH":
        confirmations.append(
            adx_direction == "BEARISH"
            and strong_adx
        )

    else:
        confirmations.append(False)


    confirmation_count = sum(confirmations)

    if confirmation_count == 3:
        quality = "STRONG"

    elif confirmation_count == 2:
        quality = "MODERATE"

    else:
        quality = "WEAK"

    return {
        "bias": bias,
        "quality": quality,

        "bullish_points": bullish_points,
        "bearish_points": bearish_points,

        "trend": trend_result["trend"],
        "slope_alignment": trend_result["slope_alignment"],

        "structure": structure_result["structure"],
        "high_structure": structure_result["high_structure"],
        "low_structure": structure_result["low_structure"],
        
        "previous_high": structure_result[
            "previous_high"
        ],

        "latest_high": structure_result[
            "latest_high"
        ],

        "previous_low": structure_result[
            "previous_low"
        ],

        "latest_low": structure_result[
            "latest_low"
        ],

        "adx_direction": strength_result["direction"],
        "adx_strength": strength_result["strength"],

        "rsi": rsi,
        "rsi_state": rsi_state,

        "macd": macd,
        "macd_signal": macd_signal,
        "macd_histogram": macd_histogram,
        "macd_direction": macd_direction,
    }