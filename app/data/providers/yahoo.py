import pandas as pd
import yfinance as yf

from app.data.providers.base import (
    MarketDataProvider,
)


class YahooProvider(MarketDataProvider):
    """
    Development / research provider.

    IMPORTANT:
    Yahoo data must not be treated as
    production-grade live market data.
    """

    @property
    def name(self) -> str:
        return "YAHOO"

    def timestamp_convention(self, interval: str) -> str:
        return "SESSION_DATE" if interval == "1d" else "START"

    @property
    def supports_live_data(self) -> bool:
        return False

    def get_ohlcv(
        self,
        ticker: str,
        period: str = "1y",
        interval: str = "1d",
    ) -> pd.DataFrame:

        ticker = ticker.strip()

        if not ticker:
            raise ValueError(
                "Ticker cannot be empty."
            )

        return yf.download(
            ticker,
            period=period,
            interval=interval,
            auto_adjust=False,
            progress=False,
        )
