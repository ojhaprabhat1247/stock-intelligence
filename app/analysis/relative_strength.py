import pandas as pd


def calculate_return(
    data: pd.DataFrame,
    lookback: int
) -> float:

    if data.empty:
        raise ValueError("Data cannot be empty.")

    if "Close" not in data.columns:
        raise ValueError("Close column is required.")

    if len(data) <= lookback:
        raise ValueError(
            f"Not enough data for lookback={lookback}."
        )

    current_price = float(data["Close"].iloc[-1])
    old_price = float(data["Close"].iloc[-1 - lookback])

    if old_price <= 0:
        raise ValueError("Invalid historical close price.")

    return (
        (current_price - old_price)
        / old_price
    ) * 100


def calculate_relative_strength(
    stock_data: pd.DataFrame,
    benchmark_data: pd.DataFrame,
    lookback: int
) -> dict:

    stock_return = calculate_return(
        stock_data,
        lookback
    )

    benchmark_return = calculate_return(
        benchmark_data,
        lookback
    )

    relative_return = (
        stock_return - benchmark_return
    )

    if relative_return > 0:
        state = "OUTPERFORMING"
    elif relative_return < 0:
        state = "UNDERPERFORMING"
    else:
        state = "EQUAL"

    return {
        "lookback": lookback,
        "stock_return": stock_return,
        "benchmark_return": benchmark_return,
        "relative_return": relative_return,
        "state": state,
    }


def analyze_relative_strength(
    stock_data: pd.DataFrame,
    benchmark_data: pd.DataFrame
) -> dict:

    periods = {
        "1M": 21,
        "3M": 63,
        "6M": 126,
    }

    results = {}

    for label, lookback in periods.items():
        results[label] = calculate_relative_strength(
            stock_data,
            benchmark_data,
            lookback
        )

    relative_1m = results["1M"]["relative_return"]
    relative_3m = results["3M"]["relative_return"]
    relative_6m = results["6M"]["relative_return"]

    if (
        relative_1m > relative_3m
        and relative_3m > relative_6m
    ):
        acceleration = "IMPROVING"

    elif (
        relative_1m < relative_3m
        and relative_3m < relative_6m
    ):
        acceleration = "WEAKENING"

    else:
        acceleration = "MIXED"

    positive_periods = sum(
        result["relative_return"] > 0
        for result in results.values()
    )

    if positive_periods == 3:
        leadership = "STRONG"
    elif positive_periods == 2:
        leadership = "MODERATE"
    elif positive_periods == 1:
        leadership = "WEAK"
    else:
        leadership = "NONE"

    return {
        "periods": results,
        "acceleration": acceleration,
        "leadership": leadership,
    }
    
def calculate_high_proximity(
    data: pd.DataFrame,
    lookback: int = 252,
    minimum_rows: int = 200,
) -> dict:

    if data.empty:
        raise ValueError(
            "Data cannot be empty."
        )

    if "Close" not in data.columns:
        raise ValueError(
            "Close column is required."
        )

    if lookback <= 0:
        raise ValueError(
            "Lookback must be greater than zero."
        )

    if minimum_rows <= 0:
        raise ValueError(
            "Minimum rows must be greater than zero."
        )

    if minimum_rows > lookback:
        raise ValueError(
            "Minimum rows cannot exceed lookback."
        )

    valid_close = (
        data["Close"]
        .dropna()
    )

    if len(valid_close) < minimum_rows:
        raise ValueError(
            "Insufficient data for high proximity. "
            f"At least {minimum_rows} valid rows "
            f"are required, but received "
            f"{len(valid_close)}."
        )

    rows_used = min(
        len(valid_close),
        lookback,
    )

    recent_close = valid_close.iloc[
        -rows_used:
    ]

    current_price = float(
        recent_close.iloc[-1]
    )

    period_high = float(
        recent_close.max()
    )

    if (
        current_price <= 0
        or period_high <= 0
    ):
        raise ValueError(
            "Invalid close price."
        )

    distance_from_high = (
        (period_high - current_price)
        / period_high
    ) * 100

    proximity = (
        current_price
        / period_high
    ) * 100

    return {
        "current_price": current_price,
        "period_high": period_high,
        "distance_from_high": (
            distance_from_high
        ),
        "proximity": proximity,
        "requested_lookback": lookback,
        "rows_used": rows_used,
        "minimum_rows": minimum_rows,
    }
    
def analyze_market_and_sector_strength(
    stock_data: pd.DataFrame,
    market_data: pd.DataFrame,
    sector_data: pd.DataFrame
) -> dict:

    market_result = analyze_relative_strength(
        stock_data,
        market_data
    )

    sector_result = analyze_relative_strength(
        stock_data,
        sector_data
    )

    market_leadership = market_result["leadership"]
    sector_leadership = sector_result["leadership"]

    if (
        market_leadership == "STRONG"
        and sector_leadership == "STRONG"
    ):
        overall_leadership = "LEADER"

    elif (
        market_leadership in {"STRONG", "MODERATE"}
        and sector_leadership in {"STRONG", "MODERATE"}
    ):
        overall_leadership = "EMERGING"

    elif (
        market_leadership == "NONE"
        and sector_leadership == "NONE"
    ):
        overall_leadership = "LAGGARD"

    else:
        overall_leadership = "MIXED"

    return {
        "market": market_result,
        "sector": sector_result,
        "overall_leadership": overall_leadership,
    }
    
def calculate_leadership_acceleration(
    relative_strength_result: dict
) -> dict:

    required_periods = {"1M", "3M", "6M"}

    if "periods" not in relative_strength_result:
        raise ValueError(
            "Relative strength periods are required."
        )

    periods = relative_strength_result["periods"]

    if not required_periods.issubset(periods):
        raise ValueError(
            "1M, 3M and 6M relative strength are required."
        )

    rs_1m = float(
        periods["1M"]["relative_return"]
    )

    rs_3m = float(
        periods["3M"]["relative_return"]
    )

    rs_6m = float(
        periods["6M"]["relative_return"]
    )

    recent_change = rs_1m - rs_3m
    medium_change = rs_3m - rs_6m

    acceleration_score = (
        (recent_change * 0.65)
        + (medium_change * 0.35)
    )

    if (
        recent_change > 0
        and medium_change > 0
    ):
        state = "ACCELERATING"

    elif (
        recent_change < 0
        and medium_change < 0
    ):
        state = "DECELERATING"

    else:
        state = "MIXED"

    return {
        "rs_1m": rs_1m,
        "rs_3m": rs_3m,
        "rs_6m": rs_6m,
        "recent_change": recent_change,
        "medium_change": medium_change,
        "acceleration_score": acceleration_score,
        "state": state,
    }

def calculate_emerging_leader_score(
    market_strength: dict,
    sector_strength: dict,
    high_proximity: dict,
    acceleration: dict,
) -> dict:

    score = 0.0

    # --------------------------------
    # 1. Market Relative Strength
    # Max = 25
    # --------------------------------

    market_positive = sum(
        market_strength["periods"][period]["relative_return"] > 0
        for period in ("1M", "3M", "6M")
    )

    score += (
        market_positive / 3
    ) * 25


    # --------------------------------
    # 2. Sector Relative Strength
    # Max = 25
    # --------------------------------

    sector_positive = sum(
        sector_strength["periods"][period]["relative_return"] > 0
        for period in ("1M", "3M", "6M")
    )

    score += (
        sector_positive / 3
    ) * 25


    # --------------------------------
    # 3. 52-Week High Proximity
    # Max = 25
    # --------------------------------

    proximity = float(
        high_proximity["proximity"]
    )

    if proximity >= 95:
        score += 25

    elif proximity >= 90:
        score += 20

    elif proximity >= 80:
        score += 12

    elif proximity >= 70:
        score += 5


    # --------------------------------
    # 4. Leadership Acceleration
    # Max = 25
    # --------------------------------

    acceleration_state = acceleration["state"]

    if acceleration_state == "ACCELERATING":
        score += 25

    elif acceleration_state == "MIXED":
        score += 10


    score = round(
        min(max(score, 0.0), 100.0),
        2
    )


    # --------------------------------
    # Classification
    # --------------------------------

    if score >= 80:
        classification = "STRONG_LEADER"

    elif score >= 65:
        classification = "EMERGING_LEADER"

    elif score >= 45:
        classification = "WATCHLIST"

    else:
        classification = "WEAK"


    return {
        "score": score,
        "classification": classification,
        "market_positive_periods": market_positive,
        "sector_positive_periods": sector_positive,
        "high_proximity": proximity,
        "acceleration": acceleration_state,
    }
