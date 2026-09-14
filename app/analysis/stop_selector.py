def select_long_stop_anchor(
    entry_price: float,
    technical_state: dict,
) -> dict:

    entry_price = float(entry_price)

    if entry_price <= 0:
        raise ValueError(
            "Entry price must be positive."
        )

    if not isinstance(
        technical_state,
        dict,
    ):
        raise ValueError(
            "Technical state must be a dictionary."
        )

    candidates = []

    latest_low = technical_state.get(
        "latest_low"
    )

    previous_low = technical_state.get(
        "previous_low"
    )

    # Most recent swing gets first priority.
    if isinstance(latest_low, dict):

        price = latest_low.get("price")

        if price is not None:
            candidates.append({
                "source": "LATEST_SWING_LOW",
                "price": float(price),
                "swing": latest_low,
            })

    if isinstance(previous_low, dict):

        price = previous_low.get("price")

        if price is not None:
            candidates.append({
                "source": "PREVIOUS_SWING_LOW",
                "price": float(price),
                "swing": previous_low,
            })

    # Select the most recent valid
    # structural low below entry price.
    for candidate in candidates:

        if (
            candidate["price"] > 0
            and candidate["price"] < entry_price
        ):
            return {
                "status": "VALID",
                "anchor_price": candidate["price"],
                "source": candidate["source"],
                "swing": candidate["swing"],
            }

    # No valid structural stop exists yet.
    return {
        "status": "WAIT_FOR_STRUCTURE",
        "anchor_price": None,
        "source": None,
        "reason": "NO_VALID_SWING_LOW_BELOW_ENTRY",
    }