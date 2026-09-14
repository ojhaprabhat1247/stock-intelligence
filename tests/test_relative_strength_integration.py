import numpy as np
import pandas as pd

from app.analysis.relative_strength import (
    analyze_relative_strength,
    calculate_high_proximity,
    calculate_leadership_acceleration,
    calculate_emerging_leader_score,
    analyze_market_and_sector_strength,
)


def make_price_data(
    start: float,
    daily_growth: float,
    rows: int = 300,
) -> pd.DataFrame:

    i = np.arange(rows)

    close = start * (
        (1 + daily_growth) ** i
    )

    return pd.DataFrame({
        "Close": close
    })


def test_full_emerging_leader_pipeline():

    stock = make_price_data(
        start=100,
        daily_growth=0.0030,
    )

    market = make_price_data(
        start=100,
        daily_growth=0.0007,
    )

    sector = make_price_data(
        start=100,
        daily_growth=0.0012,
    )

    market_strength = analyze_relative_strength(
        stock,
        market,
    )

    sector_strength = analyze_relative_strength(
        stock,
        sector,
    )

    high_proximity = calculate_high_proximity(
        stock,
        lookback=252,
    )

    acceleration = calculate_leadership_acceleration(
        market_strength
    )

    score = calculate_emerging_leader_score(
        market_strength,
        sector_strength,
        high_proximity,
        acceleration,
    )

    combined = analyze_market_and_sector_strength(
        stock,
        market,
        sector,
    )

    assert market_strength["leadership"] == "STRONG"
    assert sector_strength["leadership"] == "STRONG"

    assert high_proximity["proximity"] == 100.0

    assert combined[
        "overall_leadership"
    ] == "LEADER"

    assert score["score"] >= 75
    assert score["classification"] in {
        "EMERGING_LEADER",
        "STRONG_LEADER",
    }


def test_full_laggard_pipeline():

    stock = make_price_data(
        start=100,
        daily_growth=0.0002,
    )

    market = make_price_data(
        start=100,
        daily_growth=0.0015,
    )

    sector = make_price_data(
        start=100,
        daily_growth=0.0010,
    )

    market_strength = analyze_relative_strength(
        stock,
        market,
    )

    sector_strength = analyze_relative_strength(
        stock,
        sector,
    )

    high_proximity = calculate_high_proximity(
        stock,
        lookback=252,
    )

    acceleration = calculate_leadership_acceleration(
        market_strength
    )

    score = calculate_emerging_leader_score(
        market_strength,
        sector_strength,
        high_proximity,
        acceleration,
    )

    combined = analyze_market_and_sector_strength(
        stock,
        market,
        sector,
    )

    assert market_strength["leadership"] == "NONE"
    assert sector_strength["leadership"] == "NONE"

    assert combined[
        "overall_leadership"
    ] == "LAGGARD"

    assert score["market_positive_periods"] == 0
    assert score["sector_positive_periods"] == 0


def test_relative_strength_pipeline_returns_all_periods():

    stock = make_price_data(
        100,
        0.0020,
    )

    market = make_price_data(
        100,
        0.0010,
    )

    result = analyze_relative_strength(
        stock,
        market,
    )

    assert set(result["periods"].keys()) == {
        "1M",
        "3M",
        "6M",
    }

    for period in ("1M", "3M", "6M"):
        assert (
            result["periods"][period]["relative_return"]
            > 0
        )


def test_score_remains_bounded_in_full_pipeline():

    stock = make_price_data(
        100,
        0.0050,
    )

    market = make_price_data(
        100,
        0.0001,
    )

    sector = make_price_data(
        100,
        0.0002,
    )

    market_strength = analyze_relative_strength(
        stock,
        market,
    )

    sector_strength = analyze_relative_strength(
        stock,
        sector,
    )

    high_proximity = calculate_high_proximity(
        stock,
        252,
    )

    acceleration = calculate_leadership_acceleration(
        market_strength
    )

    result = calculate_emerging_leader_score(
        market_strength,
        sector_strength,
        high_proximity,
        acceleration,
    )

    assert 0 <= result["score"] <= 100