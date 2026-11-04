"""Market regime identification based on trend momentum, realized volatility, and ATR."""
from typing import Optional
import numpy as np
import pandas as pd

from .models import MarketRegime


class MarketRegimeDetector:
    """Classifies the prevailing market regime for Indian equities."""

    def __init__(
        self,
        high_volatility_threshold: float = 0.26,  # 26% annualized volatility
        trend_lookback_sessions: int = 20,
    ):
        self.high_volatility_threshold = high_volatility_threshold
        self.trend_lookback_sessions = trend_lookback_sessions

    def detect_regime(
        self,
        daily_bars: pd.DataFrame,
        symbol: str = "^NSEI",
    ) -> MarketRegime:
        """Determines the active MarketRegime from historical OHLCV daily bars.

        Args:
            daily_bars: DataFrame containing at least 'Close' column (and optionally High, Low).
            symbol: Ticker symbol (default: index ^NSEI).

        Returns:
            MarketRegime enum.
        """
        if daily_bars.empty or "Close" not in daily_bars or len(daily_bars) < 10:
            return MarketRegime.RANGE_BOUND_CHOP

        closes = daily_bars["Close"].dropna()
        n = len(closes)
        if n < 10:
            return MarketRegime.RANGE_BOUND_CHOP

        # 1. Realized Volatility Calculation (Annualized 252 sessions)
        returns = closes.pct_change().dropna()
        vol_window = min(n - 1, 20)
        recent_returns = returns.tail(vol_window)
        daily_vol = float(recent_returns.std()) if len(recent_returns) > 1 else 0.01
        annualized_vol = daily_vol * np.sqrt(252)

        if annualized_vol >= self.high_volatility_threshold:
            return MarketRegime.HIGH_VOLATILITY

        # 2. Trend Momentum Calculation
        window = min(n, self.trend_lookback_sessions)
        pct_return_lookback = float((closes.iloc[-1] - closes.iloc[-window]) / closes.iloc[-window])

        # Short-term and medium-term moving averages
        sma_short = float(closes.tail(min(n, 10)).mean())
        sma_med = float(closes.tail(min(n, 20)).mean())

        current_price = float(closes.iloc[-1])

        # Bull Trending: Price above MAs with positive multi-session drift
        if current_price >= sma_short >= sma_med and pct_return_lookback > 0.015:
            return MarketRegime.BULL_TRENDING

        # Bear Trending: Price below MAs with negative multi-session drift
        elif current_price <= sma_short <= sma_med and pct_return_lookback < -0.015:
            return MarketRegime.BEAR_TRENDING

        # Otherwise Range Bound Chop
        else:
            return MarketRegime.RANGE_BOUND_CHOP
