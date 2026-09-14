import pandas as pd


def find_swing_highs(
    data: pd.DataFrame,
    window: int = 3
) -> list[dict]:

    swings = []

    for i in range(window, len(data) - window):
        current_high = data["High"].iloc[i]

        left_highs = data["High"].iloc[i - window:i]
        right_highs = data["High"].iloc[i + 1:i + window + 1]

        if (
            current_high > left_highs.max()
            and current_high > right_highs.max()
        ):
            swings.append({
                "index": i,
                "date": data.index[i],
                "price": float(current_high)
            })

    return swings


def find_swing_lows(
    data: pd.DataFrame,
    window: int = 3
) -> list[dict]:

    swings = []

    for i in range(window, len(data) - window):
        current_low = data["Low"].iloc[i]

        left_lows = data["Low"].iloc[i - window:i]
        right_lows = data["Low"].iloc[i + 1:i + window + 1]

        if (
            current_low < left_lows.min()
            and current_low < right_lows.min()
        ):
            swings.append({
                "index": i,
                "date": data.index[i],
                "price": float(current_low)
            })

    return swings

def classify_market_structure(
    data: pd.DataFrame,
    window: int = 3,
    atr_column: str = "ATR14"
) -> dict:

    if data.empty:
        raise ValueError(
            "Cannot analyze empty market data."
        )

    if atr_column not in data.columns:
        raise ValueError(
            f"{atr_column} is required for "
            "ATR-based market structure."
        )

    latest_atr = float(
        data[atr_column].iloc[-1]
    )

    if pd.isna(latest_atr) or latest_atr <= 0:
        raise ValueError(
            "Invalid ATR value for market structure."
        )

    swing_highs = find_swing_highs(
        data,
        window
    )

    swing_lows = find_swing_lows(
        data,
        window
    )

    if len(swing_highs) < 2:
        raise ValueError(
            "Not enough swing highs."
        )

    if len(swing_lows) < 2:
        raise ValueError(
            "Not enough swing lows."
        )

    previous_high = swing_highs[-2]
    latest_high = swing_highs[-1]

    previous_low = swing_lows[-2]
    latest_low = swing_lows[-1]

    high_comparison = compare_swing_levels(
        new_price=latest_high["price"],
        old_price=previous_high["price"],
        atr=latest_atr
    )

    low_comparison = compare_swing_levels(
        new_price=latest_low["price"],
        old_price=previous_low["price"],
        atr=latest_atr
    )

    if high_comparison == "HIGHER":
        high_structure = "HH"

    elif high_comparison == "LOWER":
        high_structure = "LH"

    else:
        high_structure = "EH"

    if low_comparison == "HIGHER":
        low_structure = "HL"

    elif low_comparison == "LOWER":
        low_structure = "LL"

    else:
        low_structure = "EL"

    if (
        high_structure == "HH"
        and low_structure == "HL"
    ):
        structure = "BULLISH"

    elif (
        high_structure == "LH"
        and low_structure == "LL"
    ):
        structure = "BEARISH"

    else:
        structure = "MIXED"

    return {
        "structure": structure,
        "high_structure": high_structure,
        "low_structure": low_structure,
        "previous_high": previous_high,
        "latest_high": latest_high,
        "previous_low": previous_low,
        "latest_low": latest_low,
        "atr": latest_atr,
        "high_comparison": high_comparison,
        "low_comparison": low_comparison
    }
    
    
def compare_swing_levels(
    new_price: float,
    old_price: float,
    atr: float,
    tolerance_atr: float = 0.25
) -> str:

    if atr <= 0:
        raise ValueError(
            "ATR must be greater than zero."
        )

    tolerance = atr * tolerance_atr
    difference = new_price - old_price

    if difference > tolerance:
        return "HIGHER"

    elif difference < -tolerance:
        return "LOWER"

    else:
        return "EQUAL"