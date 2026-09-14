class DataLayerError(ValueError):
    """Base exception for market-data layer failures."""


class DataFreshnessError(DataLayerError):
    """Data is stale or has an unexpected timestamp."""


class DataAlignmentError(DataLayerError):
    """Stock/benchmark data cannot be safely aligned."""


class LiveProviderRequiredError(DataLayerError):
    """
    Current market session requires a
    live-capable OHLCV provider.
    """


class LivePriceRequiredError(DataLayerError):
    """
    Open market requires a valid,
    verified live/LTP price.
    """


class DataProviderError(DataLayerError):
    """Provider failed or returned unusable data."""