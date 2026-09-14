MARKET_BENCHMARKS = {
    "NSE": "^NSEI",
    "BSE": "^BSESN",
}


SECTOR_BENCHMARKS = {
    "BANKING": "^NSEBANK",
    "IT": "^CNXIT",
    "AUTO": "^CNXAUTO",
    "PHARMA": "^CNXPHARMA",
    "FMCG": "^CNXFMCG",
    "METAL": "^CNXMETAL",
    "REALTY": "^CNXREALTY",
    "ENERGY": "^CNXENERGY",
}


STOCK_UNIVERSE = {
    "RELIANCE": {
        "exchange": "NSE",
        "sector": "ENERGY",
    },

    "TCS": {
        "exchange": "NSE",
        "sector": "IT",
    },

    "INFY": {
        "exchange": "NSE",
        "sector": "IT",
    },

    "HDFCBANK": {
        "exchange": "NSE",
        "sector": "BANKING",
    },

    "ICICIBANK": {
        "exchange": "NSE",
        "sector": "BANKING",
    },

    "SBIN": {
        "exchange": "NSE",
        "sector": "BANKING",
    },

    "MARUTI": {
        "exchange": "NSE",
        "sector": "AUTO",
    },

    "SUNPHARMA": {
        "exchange": "NSE",
        "sector": "PHARMA",
    },

    "HINDUNILVR": {
        "exchange": "NSE",
        "sector": "FMCG",
    },

    "TATASTEEL": {
        "exchange": "NSE",
        "sector": "METAL",
    },
}


def get_stock_config(
    symbol: str,
) -> dict:

    symbol = symbol.strip().upper()

    if not symbol:
        raise ValueError(
            "Symbol cannot be empty."
        )

    if symbol not in STOCK_UNIVERSE:
        raise ValueError(
            f"Unknown stock symbol: {symbol}"
        )

    config = STOCK_UNIVERSE[
        symbol
    ]

    exchange = config[
        "exchange"
    ]

    sector = config[
        "sector"
    ]

    market_benchmark = (
        MARKET_BENCHMARKS.get(
            exchange
        )
    )

    sector_benchmark = (
        SECTOR_BENCHMARKS.get(
            sector
        )
    )

    if market_benchmark is None:
        raise ValueError(
            f"No market benchmark "
            f"configured for {exchange}"
        )

    if sector_benchmark is None:
        raise ValueError(
            f"No sector benchmark "
            f"configured for {sector}"
        )

    return {
        "symbol": symbol,
        "exchange": exchange,
        "sector": sector,
        "market_benchmark": (
            market_benchmark
        ),
        "sector_benchmark": (
            sector_benchmark
        ),
    }


def get_all_symbols() -> list[str]:

    return list(
        STOCK_UNIVERSE.keys()
    )