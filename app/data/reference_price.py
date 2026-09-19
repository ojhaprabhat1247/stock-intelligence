import pandas as pd
from math import isfinite


def get_reference_price(
    daily_data: pd.DataFrame,
    market_session: str,
    live_price: float | None = None,
) -> dict:

    if daily_data.empty:
        raise ValueError(
            "Daily market data is empty."
        )

    if "Close" not in daily_data.columns:
        raise ValueError(
            "Close column is required."
        )

    last_close = float(
        daily_data["Close"].iloc[-1]
    )

    if not isfinite(last_close) or last_close <= 0:
        raise ValueError(
            "Last closing price must be positive."
        )

    # Market open:
    # Current live/LTP price is the reference.
    if market_session in {"OPEN", "SPECIAL_OPEN"}:

        if live_price is None:
            raise ValueError(
                "Live price is required "
                "when market is open."
            )

        live_price = float(live_price)

        if not isfinite(live_price) or live_price <= 0:
            raise ValueError(
                "Live price must be positive."
            )

        return {
            "price": live_price,
            "source": "LIVE_PRICE",
            "market_session": market_session,
            "last_close": last_close,
        }

    # Market closed / weekend / holiday:
    # Last completed closing price is used.
    return {
        "price": last_close,
        "source": "LAST_CLOSE",
        "market_session": market_session,
        "last_close": last_close,
    }
