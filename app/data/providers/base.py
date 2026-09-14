from abc import ABC, abstractmethod

import pandas as pd


class MarketDataProvider(ABC):

    @property
    @abstractmethod
    def name(self) -> str:
        raise NotImplementedError

    @property
    @abstractmethod
    def supports_live_data(self) -> bool:
        raise NotImplementedError

    @property
    def supports_live_price(self) -> bool:
        """
        Whether this provider can return a verified
        current/LTP price during an open market.
        """
        return False

    @abstractmethod
    def get_ohlcv(
        self,
        ticker: str,
        period: str = "1y",
        interval: str = "1d",
    ) -> pd.DataFrame:
        raise NotImplementedError

    def get_stock_data(
        self,
        ticker: str,
        period: str = "1y",
        interval: str = "1d",
    ) -> pd.DataFrame:

        return self.get_ohlcv(
            ticker=ticker,
            period=period,
            interval=interval,
        )

    def get_benchmark_data(
        self,
        ticker: str,
        period: str = "1y",
        interval: str = "1d",
    ) -> pd.DataFrame:

        return self.get_ohlcv(
            ticker=ticker,
            period=period,
            interval=interval,
        )

    def get_live_price(
        self,
        ticker: str,
    ) -> float:

        raise NotImplementedError(
            f"{self.name} does not support "
            "live price retrieval."
        )