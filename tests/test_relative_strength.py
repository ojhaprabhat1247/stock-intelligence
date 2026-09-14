import pandas as pd
import pytest

from app.analysis.relative_strength import (
    calculate_return,
    calculate_relative_strength,
    analyze_relative_strength,
    calculate_high_proximity,
    analyze_market_and_sector_strength,
    calculate_leadership_acceleration,
    calculate_emerging_leader_score,
)


def make_data(start, step, rows=150):
    close = [
        start + (i * step)
        for i in range(rows)
    ]

    return pd.DataFrame({
        "Close": close
    })


def test_calculate_return_positive():
    data = make_data(
        start=100,
        step=1
    )

    result = calculate_return(
        data,
        lookback=21
    )

    assert result > 0


def test_stock_outperforms_benchmark():
    stock = make_data(
        start=100,
        step=1.5
    )

    benchmark = make_data(
        start=100,
        step=0.5
    )

    result = calculate_relative_strength(
        stock,
        benchmark,
        lookback=21
    )

    assert result["state"] == "OUTPERFORMING"
    assert result["relative_return"] > 0


def test_stock_underperforms_benchmark():
    stock = make_data(
        start=100,
        step=0.3
    )

    benchmark = make_data(
        start=100,
        step=1.0
    )

    result = calculate_relative_strength(
        stock,
        benchmark,
        lookback=21
    )

    assert result["state"] == "UNDERPERFORMING"
    assert result["relative_return"] < 0


def test_equal_performance():
    stock = make_data(
        start=100,
        step=1
    )

    benchmark = make_data(
        start=100,
        step=1
    )

    result = calculate_relative_strength(
        stock,
        benchmark,
        lookback=21
    )

    assert result["state"] == "EQUAL"
    assert result["relative_return"] == pytest.approx(
        0.0,
        abs=1e-9
    )


def test_strong_leadership():
    stock = make_data(
        start=100,
        step=1.5
    )

    benchmark = make_data(
        start=100,
        step=0.5
    )

    result = analyze_relative_strength(
        stock,
        benchmark
    )

    assert result["leadership"] == "STRONG"


def test_missing_close_raises_error():
    data = pd.DataFrame({
        "Open": [100, 101, 102]
    })

    with pytest.raises(ValueError):
        calculate_return(
            data,
            lookback=1
        )


def test_insufficient_data_raises_error():
    data = pd.DataFrame({
        "Close": [100, 101, 102]
    })

    with pytest.raises(ValueError):
        calculate_return(
            data,
            lookback=21
        )


def test_invalid_old_price_raises_error():
    data = pd.DataFrame({
        "Close": [0, 10, 20]
    })

    with pytest.raises(ValueError):
        calculate_return(
            data,
            lookback=2
        )
        
def test_high_proximity_at_high():
    data = pd.DataFrame({
        "Close": list(range(1, 253))
    })

    result = calculate_high_proximity(
        data,
        lookback=252
    )

    assert result["current_price"] == 252
    assert result["period_high"] == 252
    assert result["distance_from_high"] == pytest.approx(0.0)
    assert result["proximity"] == pytest.approx(100.0)


def test_high_proximity_below_high():
    prices = list(range(1, 252)) + [200]

    data = pd.DataFrame({
        "Close": prices
    })

    result = calculate_high_proximity(
        data,
        lookback=252
    )

    assert result["period_high"] == 251
    assert result["current_price"] == 200

    assert result["distance_from_high"] == pytest.approx(
        ((251 - 200) / 251) * 100
    )

    assert result["proximity"] == pytest.approx(
        (200 / 251) * 100
    )


def test_high_proximity_insufficient_data():
    data = pd.DataFrame({
        "Close": [100] * 100
    })

    with pytest.raises(ValueError):
        calculate_high_proximity(
            data,
            lookback=252
        )


def test_high_proximity_invalid_lookback():
    data = pd.DataFrame({
        "Close": [100] * 252
    })

    with pytest.raises(ValueError):
        calculate_high_proximity(
            data,
            lookback=0
        )
        
def test_market_and_sector_leader():
    stock = make_data(
        start=100,
        step=2.0
    )

    market = make_data(
        start=100,
        step=0.5
    )

    sector = make_data(
        start=100,
        step=0.8
    )

    result = analyze_market_and_sector_strength(
        stock,
        market,
        sector
    )

    assert result["overall_leadership"] == "LEADER"


def test_market_and_sector_laggard():
    stock = make_data(
        start=100,
        step=0.2
    )

    market = make_data(
        start=100,
        step=1.0
    )

    sector = make_data(
        start=100,
        step=0.8
    )

    result = analyze_market_and_sector_strength(
        stock,
        market,
        sector
    )

    assert result["overall_leadership"] == "LAGGARD"


def test_market_and_sector_mixed():
    stock = make_data(
        start=100,
        step=0.7
    )

    market = make_data(
        start=100,
        step=0.4
    )

    sector = make_data(
        start=100,
        step=1.0
    )

    result = analyze_market_and_sector_strength(
        stock,
        market,
        sector
    )

    assert result["overall_leadership"] == "MIXED"
    
def test_leadership_accelerating():
    result = {
        "periods": {
            "1M": {
                "relative_return": 12.0
            },
            "3M": {
                "relative_return": 6.0
            },
            "6M": {
                "relative_return": 2.0
            },
        }
    }

    output = calculate_leadership_acceleration(
        result
    )

    assert output["state"] == "ACCELERATING"
    assert output["recent_change"] == pytest.approx(6.0)
    assert output["medium_change"] == pytest.approx(4.0)

    expected_score = (
        (6.0 * 0.65)
        + (4.0 * 0.35)
    )

    assert output[
        "acceleration_score"
    ] == pytest.approx(expected_score)


def test_leadership_decelerating():
    result = {
        "periods": {
            "1M": {
                "relative_return": 1.0
            },
            "3M": {
                "relative_return": 5.0
            },
            "6M": {
                "relative_return": 9.0
            },
        }
    }

    output = calculate_leadership_acceleration(
        result
    )

    assert output["state"] == "DECELERATING"
    assert output["acceleration_score"] < 0


def test_leadership_acceleration_mixed():
    result = {
        "periods": {
            "1M": {
                "relative_return": 8.0
            },
            "3M": {
                "relative_return": 4.0
            },
            "6M": {
                "relative_return": 6.0
            },
        }
    }

    output = calculate_leadership_acceleration(
        result
    )

    assert output["state"] == "MIXED"


def test_leadership_acceleration_missing_periods():
    result = {
        "periods": {
            "1M": {
                "relative_return": 5.0
            }
        }
    }

    with pytest.raises(ValueError):
        calculate_leadership_acceleration(
            result
        )


def test_leadership_acceleration_missing_periods_key():
    result = {}

    with pytest.raises(ValueError):
        calculate_leadership_acceleration(
            result
        )

def test_emerging_leader_strong():
    market_strength = {
        "periods": {
            "1M": {"relative_return": 8.0},
            "3M": {"relative_return": 6.0},
            "6M": {"relative_return": 4.0},
        }
    }

    sector_strength = {
        "periods": {
            "1M": {"relative_return": 7.0},
            "3M": {"relative_return": 5.0},
            "6M": {"relative_return": 3.0},
        }
    }

    high_proximity = {
        "proximity": 97.0
    }

    acceleration = {
        "state": "ACCELERATING"
    }

    result = calculate_emerging_leader_score(
        market_strength,
        sector_strength,
        high_proximity,
        acceleration,
    )

    assert result["score"] == 100.0
    assert result["classification"] == "STRONG_LEADER"


def test_emerging_leader_watchlist():
    market_strength = {
        "periods": {
            "1M": {"relative_return": 5.0},
            "3M": {"relative_return": 2.0},
            "6M": {"relative_return": -1.0},
        }
    }

    sector_strength = {
        "periods": {
            "1M": {"relative_return": 3.0},
            "3M": {"relative_return": -2.0},
            "6M": {"relative_return": -4.0},
        }
    }

    high_proximity = {
        "proximity": 82.0
    }

    acceleration = {
        "state": "MIXED"
    }

    result = calculate_emerging_leader_score(
        market_strength,
        sector_strength,
        high_proximity,
        acceleration,
    )

    assert 45 <= result["score"] < 65
    assert result["classification"] == "WATCHLIST"


def test_emerging_leader_weak():
    market_strength = {
        "periods": {
            "1M": {"relative_return": -1.0},
            "3M": {"relative_return": -3.0},
            "6M": {"relative_return": -5.0},
        }
    }

    sector_strength = {
        "periods": {
            "1M": {"relative_return": -2.0},
            "3M": {"relative_return": -4.0},
            "6M": {"relative_return": -6.0},
        }
    }

    high_proximity = {
        "proximity": 60.0
    }

    acceleration = {
        "state": "DECELERATING"
    }

    result = calculate_emerging_leader_score(
        market_strength,
        sector_strength,
        high_proximity,
        acceleration,
    )

    assert result["score"] == 0.0
    assert result["classification"] == "WEAK"


def test_emerging_leader_moderate():
    market_strength = {
        "periods": {
            "1M": {"relative_return": 5.0},
            "3M": {"relative_return": 3.0},
            "6M": {"relative_return": 1.0},
        }
    }

    sector_strength = {
        "periods": {
            "1M": {"relative_return": 4.0},
            "3M": {"relative_return": 2.0},
            "6M": {"relative_return": -1.0},
        }
    }

    high_proximity = {
        "proximity": 91.0
    }

    acceleration = {
        "state": "MIXED"
    }

    result = calculate_emerging_leader_score(
        market_strength,
        sector_strength,
        high_proximity,
        acceleration,
    )

    assert 65 <= result["score"] < 80
    assert result["classification"] == "EMERGING_LEADER"


def test_emerging_leader_score_is_bounded():
    market_strength = {
        "periods": {
            "1M": {"relative_return": 100.0},
            "3M": {"relative_return": 100.0},
            "6M": {"relative_return": 100.0},
        }
    }

    sector_strength = {
        "periods": {
            "1M": {"relative_return": 100.0},
            "3M": {"relative_return": 100.0},
            "6M": {"relative_return": 100.0},
        }
    }

    high_proximity = {
        "proximity": 150.0
    }

    acceleration = {
        "state": "ACCELERATING"
    }

    result = calculate_emerging_leader_score(
        market_strength,
        sector_strength,
        high_proximity,
        acceleration,
    )

    assert result["score"] <= 100       
