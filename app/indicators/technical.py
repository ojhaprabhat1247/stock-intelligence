import pandas as pd


def calculate_ema(data: pd.DataFrame, period: int) -> pd.Series:
    return data["Close"].ewm(
        span=period,
        adjust=False
    ).mean()


def calculate_rsi(
    data: pd.DataFrame,
    period: int = 14
) -> pd.Series:

    delta = data["Close"].diff()

    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False
    ).mean()

    avg_loss = loss.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False
    ).mean()

    rs = avg_gain / avg_loss

    return 100 - (100 / (1 + rs))


def calculate_atr(
    data: pd.DataFrame,
    period: int = 14
) -> pd.Series:

    previous_close = data["Close"].shift(1)

    high_low = data["High"] - data["Low"]
    high_close = (data["High"] - previous_close).abs()
    low_close = (data["Low"] - previous_close).abs()

    true_range = pd.concat(
        [high_low, high_close, low_close],
        axis=1
    ).max(axis=1)

    return true_range.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False
    ).mean()

def calculate_macd(
    data: pd.DataFrame,
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9
) -> tuple[pd.Series, pd.Series, pd.Series]:

    fast_ema = data["Close"].ewm(
        span=fast_period,
        adjust=False
    ).mean()

    slow_ema = data["Close"].ewm(
        span=slow_period,
        adjust=False
    ).mean()

    macd_line = fast_ema - slow_ema

    signal_line = macd_line.ewm(
        span=signal_period,
        adjust=False
    ).mean()

    histogram = macd_line - signal_line

    return macd_line, signal_line, histogram


def calculate_adx(
    data: pd.DataFrame,
    period: int = 14
) -> tuple[pd.Series, pd.Series, pd.Series]:

    high = data["High"]
    low = data["Low"]
    close = data["Close"]

    previous_close = close.shift(1)

    high_low = high - low
    high_close = (high - previous_close).abs()
    low_close = (low - previous_close).abs()

    true_range = pd.concat(
        [high_low, high_close, low_close],
        axis=1
    ).max(axis=1)

    atr = true_range.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False
    ).mean()

    up_move = high.diff()
    down_move = -low.diff()

    plus_dm = up_move.where(
        (up_move > down_move) & (up_move > 0),
        0.0
    )

    minus_dm = down_move.where(
        (down_move > up_move) & (down_move > 0),
        0.0
    )

    plus_dm_smoothed = plus_dm.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False
    ).mean()

    minus_dm_smoothed = minus_dm.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False
    ).mean()

    plus_di = 100 * (
        plus_dm_smoothed / atr
    )

    minus_di = 100 * (
        minus_dm_smoothed / atr
    )

    di_sum = plus_di + minus_di

    dx = 100 * (
        (plus_di - minus_di).abs()
        / di_sum.replace(0, float("nan"))
    )

    adx = dx.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False
    ).mean()

    return adx, plus_di, minus_di


def add_basic_indicators(
    data: pd.DataFrame
) -> pd.DataFrame:

    df = data.copy()

    df["EMA20"] = calculate_ema(df, 20)
    df["EMA50"] = calculate_ema(df, 50)
    df["EMA200"] = calculate_ema(df, 200)

    df["RSI14"] = calculate_rsi(df, 14)

    df["ATR14"] = calculate_atr(df, 14)

    df["VolumeAvg20"] = (
        df["Volume"]
        .rolling(window=20)
        .mean()
    )

    df["VolumeRatio"] = (
        df["Volume"] / df["VolumeAvg20"]
    )
    
    (
        df["MACD"],
        df["MACDSignal"],
        df["MACDHistogram"]
    ) = calculate_macd(df)
    
    df["ADX14"], df["PlusDI14"], df["MinusDI14"] = (
    calculate_adx(df, 14)
    )
    
    return df