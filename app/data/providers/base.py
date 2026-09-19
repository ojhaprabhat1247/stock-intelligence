from abc import ABC, abstractmethod

import pandas as pd


class MarketDataProvider(ABC):

    def timestamp_convention(self, interval: str) -> str:
        """Unknown adapters must explicitly declare their candle timestamp semantics."""
        return "UNKNOWN"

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
        Provider can return an LTP/current-price value.

        This does NOT mean that the quote contains a
        verifiable exchange timestamp.
        """
        return False

    @property
    def supports_verified_live_quote(self) -> bool:
        """
        True only when the provider can return a live
        quote whose exchange/feed timestamp can be
        independently freshness-validated.

        A timestamp-less REST LTP must return False.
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
